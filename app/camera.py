"""RTSP-Kameras: Capture-Threads, Bewegungsmelder, Snapshots und Clips."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .db import Database, now_iso
from .motion import is_night_frame, motion_bbox, motion_score

log = logging.getLogger("wildwacht.camera")

try:  # OpenCV ist im LXC installiert; Tests können ohne cv2 laufen.
    import cv2  # type: ignore
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover - nur Fallback
    cv2 = None  # type: ignore
    np = None  # type: ignore


def _ensure_ffmpeg_options() -> None:
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")


def open_capture(url: str, timeout_seconds: int = 10):
    """Öffnet einen RTSP-Stream mit OpenCV/FFmpeg (TCP, Timeout)."""
    if cv2 is None:
        raise RuntimeError("OpenCV (opencv-python-headless) ist nicht installiert")
    _ensure_ffmpeg_options()
    params = []
    try:
        if hasattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC"):
            params = [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                int(timeout_seconds * 1000),
                cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                int(timeout_seconds * 1000),
            ]
    except Exception:
        params = []
    try:
        if params:
            return cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
    except (TypeError, cv2.error):
        pass
    return cv2.VideoCapture(url, cv2.CAP_FFMPEG)


def test_rtsp(url: str, timeout_seconds: int = 8) -> dict:
    """Testet eine RTSP-URL und liefert ein Ergebnis-Dict."""
    if cv2 is None:
        return {"ok": False, "message": "OpenCV ist nicht installiert", "width": 0, "height": 0}
    cap = None
    try:
        cap = open_capture(url, timeout_seconds)
        if not cap or not cap.isOpened():
            return {
                "ok": False,
                "message": "Verbindung fehlgeschlagen (URL, Zugangsdaten oder Netzwerk prüfen)",
                "width": 0,
                "height": 0,
            }
        frame = None
        for _ in range(3):
            ok, candidate = cap.read()
            if ok and candidate is not None:
                frame = candidate
                break
        if frame is None:
            return {
                "ok": False,
                "message": "Stream geöffnet, aber kein Bild empfangen",
                "width": 0,
                "height": 0,
            }
        height, width = frame.shape[:2]
        return {
            "ok": True,
            "message": "Stream erreichbar",
            "width": int(width),
            "height": int(height),
        }
    except Exception as exc:  # noqa: BLE001 - Fehler für UI
        return {"ok": False, "message": f"Fehler: {exc}"[:300], "width": 0, "height": 0}
    finally:
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass


class CameraWorker(threading.Thread):
    """Ein Capture-Thread pro Kamera."""

    def __init__(self, manager: "CameraManager", camera: dict):
        super().__init__(name=f"wildwacht-cam-{camera['id']}", daemon=True)
        self.manager = manager
        self.camera = dict(camera)
        self.camera_id = int(camera["id"])
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._latest_jpeg: bytes | None = None
        self._latest_at: str | None = None
        self._last_encode = 0.0
        self._fps = 0.0
        self._fps_frames = 0
        self._fps_since = 0.0
        self.state = "connecting"
        self.last_error = ""
        self._prev_small = None
        self._frame_counter = 0
        self._next_event_allowed = 0.0
        self._clip: dict | None = None
        self._burst: dict | None = None
        self._preroll: deque = deque()
        self._preroll_last = 0.0
        self._is_night = False
        self._runtime_settings: dict | None = None
        self._runtime_settings_at = 0.0

    # ── Status ─────────────────────────────────────────────────────────────
    def status(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "last_frame_at": self._latest_at,
                "last_error": self.last_error,
                "fps": round(self._fps, 1),
                "night": self._is_night,
            }

    def latest_jpeg(self) -> bytes | None:
        with self._lock:
            return self._latest_jpeg

    def stop(self) -> None:
        self._stop_event.set()

    # ── Hauptschleife ──────────────────────────────────────────────────────
    def run(self) -> None:
        if cv2 is None:
            self.state = "error"
            self.last_error = "OpenCV ist nicht installiert"
            return
        while not self._stop_event.is_set():
            cap = None
            try:
                self.state = "connecting"
                self.last_error = ""
                cap = open_capture(
                    self.camera["rtsp_url"],
                    self.manager.settings.rtsp_timeout_seconds,
                )
                if not cap or not cap.isOpened():
                    self.state = "offline"
                    self.last_error = "Verbindung fehlgeschlagen"
                    self._stop_event.wait(5)
                    continue
                self.state = "online"
                self._fps_since = time.monotonic()
                self._prev_small = None
                self._preroll.clear()
                self._preroll_last = 0.0
                while not self._stop_event.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        self.state = "offline"
                        self.last_error = "Stream getrennt"
                        break
                    self._process_frame(frame)
            except Exception as exc:  # noqa: BLE001 - Worker bleibt am Leben
                self.state = "error"
                self.last_error = str(exc)[:300]
                log.warning("Kamera %s: %s", self.camera_id, exc)
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
                self._finish_burst()
                self._finish_clip()
                if not self._stop_event.is_set():
                    self._stop_event.wait(3)
        self._finish_burst()
        self._finish_clip()

    def _get_runtime_settings(self, now: float) -> dict:
        """Globale DB-Einstellungen (max. alle 2 s neu lesen)."""
        if (
            self._runtime_settings is None
            or now - self._runtime_settings_at >= 2.0
            or now < self._runtime_settings_at
        ):
            try:
                self._runtime_settings = self.manager.db.get_settings()
            except Exception:  # noqa: BLE001
                self._runtime_settings = {}
            self._runtime_settings_at = now
        return self._runtime_settings or {}

    def _effective_profile(self) -> tuple[float, int]:
        """Wirksame Empfindlichkeit/Cooldown je nach Tag/Nacht-Profil."""
        if self._is_night and self.camera.get("night_sensitivity") is not None:
            sensitivity = float(self.camera["night_sensitivity"])
        else:
            sensitivity = float(self.camera.get("motion_sensitivity") or 0.0015)
        if (
            self._is_night
            and self.camera.get("night_cooldown_seconds") is not None
        ):
            cooldown = int(self.camera["night_cooldown_seconds"])
        else:
            cooldown = int(self.camera.get("cooldown_seconds") or 20)
        return sensitivity, max(0, cooldown)

    def _process_frame(self, frame, now: float | None = None) -> None:
        if now is None:
            now = time.monotonic()
        settings = self.manager.settings
        db_settings = self._get_runtime_settings(now)
        preview = frame
        height, width = frame.shape[:2]
        if width > settings.preview_max_width:
            scale = settings.preview_max_width / float(width)
            preview = cv2.resize(
                frame, (settings.preview_max_width, max(2, int(height * scale))),
                interpolation=cv2.INTER_AREA,
            )

        # FPS ungefähr alle 2 Sekunden aktualisieren
        self._fps_frames += 1
        elapsed = now - self._fps_since
        if elapsed >= 2.0:
            self._fps = self._fps_frames / elapsed
            self._fps_frames = 0
            self._fps_since = now

        # Vorschaubild (max. ~6 JPEGs/s) für Live-Ansicht
        if now - self._last_encode >= 1.0 / 6.0:
            ok, jpg = cv2.imencode(
                ".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 82]
            )
            if ok:
                with self._lock:
                    self._latest_jpeg = jpg.tobytes()
                    self._latest_at = now_iso()
                self._last_encode = now

        # Pre-Roll-Puffer für Clips (letzte Sekunden vor Bewegungsauslösung)
        clip_fps = max(1, int(settings.clip_fps))
        preroll_seconds = int(db_settings.get("clip_preroll_seconds") or 0)
        if preroll_seconds > 0:
            maxlen = max(1, min(50, preroll_seconds * clip_fps))
            if self._preroll.maxlen != maxlen:
                self._preroll = deque(list(self._preroll)[-maxlen:], maxlen=maxlen)
            if self._preroll_last == 0.0 or now - self._preroll_last >= 1.0 / clip_fps:
                self._preroll.append(preview.copy())
                self._preroll_last = now
        else:
            self._preroll.clear()

        # Bewegungsprüfung auf 160x120 Graustufen
        self._frame_counter += 1
        if self._frame_counter % max(1, settings.motion_check_interval) == 0:
            small = cv2.resize(preview, (160, 120), interpolation=cv2.INTER_AREA)
            self._is_night = is_night_frame(small)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            gray = cv2.GaussianBlur(gray, (5, 5), 0)
            if self._prev_small is not None:
                zones = self.camera.get("motion_zones") or []
                score = motion_score(self._prev_small, gray, zones=zones)
                threshold, cooldown = self._effective_profile()
                if (
                    score >= threshold
                    and now >= self._next_event_allowed
                    and self._clip is None
                    and self._burst is None
                ):
                    bbox = motion_bbox(self._prev_small, gray, zones=zones)
                    self._trigger_event(preview, score, now, bbox=bbox)
                    self._next_event_allowed = now + max(1, cooldown)
            self._prev_small = gray

        # Burst-Frames (mehrere Bilder pro Ereignis)
        if self._burst is not None:
            self._advance_burst(preview, now)

        # Clip-Frames schreiben
        if self._clip is not None:
            self._write_clip_frame(preview, now)

    def _trigger_event(
        self,
        preview,
        score: float,
        now: float,
        bbox: dict[str, float] | None = None,
    ) -> None:
        settings = self.manager.settings
        started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        stem = f"{stamp}-{uuid.uuid4().hex[:8]}"
        snap_rel = f"events/{self.camera_id}/{stem}.jpg"
        snap_path = self.manager.media_dir / snap_rel
        try:
            snap_path.parent.mkdir(parents=True, exist_ok=True)
            ok, jpg = cv2.imencode(
                ".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 88]
            )
            if ok:
                snap_path.write_bytes(jpg.tobytes())
        except OSError as exc:
            log.warning("Snapshot konnte nicht gespeichert werden: %s", exc)
            snap_rel = ""

        db_settings = self._get_runtime_settings(now)
        burst_frames = min(5, max(1, int(db_settings.get("burst_frames") or 1)))
        burst_interval = max(100, int(db_settings.get("burst_interval_ms") or 700)) / 1000.0
        ai_status = (
            "capturing"
            if self.manager.ai_enabled and burst_frames > 1 and snap_rel
            else ("pending" if self.manager.ai_enabled else "disabled")
        )
        event = self.manager.db.create_event(
            camera_id=self.camera_id,
            camera_name=self.camera["name"],
            started_at=started,
            snapshot=snap_rel,
            motion_score=float(score),
            motion_bbox=bbox,
            ai_status=ai_status,
            frames=[snap_rel] if snap_rel else [],
        )
        log.info(
            "Ereignis #%s (Kamera %s, Bewegung %.4f, Nacht=%s)",
            event["id"],
            self.camera_id,
            score,
            self._is_night,
        )

        if burst_frames > 1 and snap_rel:
            self._burst = {
                "event_id": int(event["id"]),
                "dir_rel": f"events/{self.camera_id}",
                "stem": stem,
                "index": 1,
                "total": burst_frames,
                "next_at": now + burst_interval,
                "interval": burst_interval,
            }

        if db_settings.get("clip_enabled") and shutil.which("ffmpeg"):
            clip_rel = f"events/{self.camera_id}/{stem}.mp4"
            clip_path = self.manager.media_dir / clip_rel
            try:
                clip_path.parent.mkdir(parents=True, exist_ok=True)
                self._start_clip(
                    preview=preview,
                    clip_path=clip_path,
                    clip_rel=clip_rel,
                    event_id=int(event["id"]),
                    seconds=int(db_settings.get("clip_seconds") or settings.clip_seconds_default),
                    now=now,
                )
            except Exception as exc:  # noqa: BLE001 - Clip ist optional
                log.warning("Clip konnte nicht gestartet werden: %s", exc)
                self._clip = None

    def _advance_burst(self, preview, now: float) -> None:
        burst = self._burst
        if burst is None or now < burst["next_at"]:
            return
        index = int(burst["index"]) + 1
        total = int(burst["total"])
        rel = f"{burst['dir_rel']}/{burst['stem']}-f{index}.jpg"
        path = self.manager.media_dir / rel
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            ok, jpg = cv2.imencode(
                ".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 88]
            )
            if ok and path.write_bytes(jpg.tobytes()) > 0:
                self.manager.db.add_event_frame(int(burst["event_id"]), rel)
        except OSError as exc:
            log.warning("Burst-Frame konnte nicht gespeichert werden: %s", exc)
        burst["index"] = index
        if index >= total:
            self._finish_burst()
        else:
            burst["next_at"] = now + float(burst["interval"])

    def _finish_burst(self) -> None:
        burst = self._burst
        self._burst = None
        if not burst:
            return
        if self.manager.ai_enabled:
            self.manager.db.update_event_status(int(burst["event_id"]), "pending")

    # ── Clip-Aufnahme via ffmpeg ───────────────────────────────────────────
    def _start_clip(
        self,
        *,
        preview,
        clip_path: Path,
        clip_rel: str,
        event_id: int,
        seconds: int,
        now: float,
    ) -> None:
        height, width = preview.shape[:2]
        width -= width % 2
        height -= height % 2
        fps = max(1, int(self.manager.settings.clip_fps))
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "28",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(clip_path),
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._clip = {
            "proc": proc,
            "path": clip_path,
            "rel": clip_rel,
            "event_id": event_id,
            "size": (width, height),
            "fps": fps,
            "next_frame": now + 1.0 / fps,
            "end": now + max(1, seconds),
        }
        # Pre-Roll aus dem Zwischenpuffer schreiben, danach das aktuelle Bild.
        for frame in list(self._preroll):
            if not self._write_clip_raw(frame):
                break
        if self._clip is not None:
            self._write_clip_raw(preview)
        self._preroll.clear()

    def _write_clip_raw(self, preview) -> bool:
        clip = self._clip
        if clip is None:
            return False
        proc = clip["proc"]
        if proc.poll() is not None:
            self._finish_clip()
            return False
        width, height = clip["size"]
        frame = preview
        if frame.shape[1] != width or frame.shape[0] != height:
            frame = frame[:height, :width]
        try:
            assert proc.stdin is not None
            proc.stdin.write(frame.tobytes())
            return True
        except (BrokenPipeError, OSError):
            self._finish_clip()
            return False

    def _write_clip_frame(self, preview, now: float) -> None:
        clip = self._clip
        if clip is None:
            return
        if now < clip["next_frame"]:
            return
        if not self._write_clip_raw(preview):
            return
        clip = self._clip
        if clip is None:
            return
        clip["next_frame"] = now + 1.0 / clip["fps"]
        if now >= clip["end"]:
            self._finish_clip()

    def _finish_clip(self) -> None:
        clip = self._clip
        self._clip = None
        if not clip:
            return
        proc: subprocess.Popen = clip["proc"]
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        path: Path = clip["path"]
        if proc.returncode == 0 and path.exists() and path.stat().st_size > 0:
            self.manager.db.set_event_clip(
                int(clip["event_id"]), clip["rel"], ended_at=now_iso()
            )
        else:
            log.warning("Clip-Erstellung fehlgeschlagen (Exit %s)", proc.returncode)
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            self.manager.db.set_event_clip(
                int(clip["event_id"]), "", ended_at=now_iso()
            )


class CameraManager:
    """Verwaltet die Capture-Threads passend zu den Kameras in der DB."""

    def __init__(
        self,
        db: Database,
        media_dir: Path,
        settings: Settings,
        *,
        ai_enabled: bool = False,
        start_workers: bool = True,
    ):
        self.db = db
        self.media_dir = Path(media_dir)
        self.settings = settings
        self.ai_enabled = bool(ai_enabled)
        self.start_workers = bool(start_workers)
        self._lock = threading.RLock()
        self._workers: dict[int, CameraWorker] = {}

    def start(self) -> None:
        self.sync()

    def stop(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            worker.stop()
        for worker in workers:
            worker.join(timeout=3)

    def sync(self) -> None:
        cameras = {int(cam["id"]): cam for cam in self.db.list_cameras()}
        with self._lock:
            for camera_id, worker in list(self._workers.items()):
                cam = cameras.get(camera_id)
                if (
                    cam is None
                    or not cam["enabled"]
                    or not self.start_workers
                    or self._needs_restart(worker.camera, cam)
                ):
                    worker.stop()
                    worker.join(timeout=2)
                    self._workers.pop(camera_id, None)
            if not self.start_workers:
                return
            for camera_id, cam in cameras.items():
                if cam["enabled"] and camera_id not in self._workers:
                    self._start_worker(cam)

    @staticmethod
    def _needs_restart(old: dict, new: dict) -> bool:
        keys = (
            "name",
            "rtsp_url",
            "motion_sensitivity",
            "cooldown_seconds",
            "night_sensitivity",
            "night_cooldown_seconds",
            "motion_zones",
        )
        return any(old.get(key) != new.get(key) for key in keys)

    def _start_worker(self, camera: dict) -> None:
        worker = CameraWorker(self, camera)
        self._workers[int(camera["id"])] = worker
        worker.start()

    def get_worker(self, camera_id: int) -> CameraWorker | None:
        with self._lock:
            return self._workers.get(int(camera_id))

    def latest_jpeg(self, camera_id: int) -> bytes | None:
        worker = self.get_worker(camera_id)
        return worker.latest_jpeg() if worker else None

    def camera_status(self, camera: dict) -> dict:
        if not camera.get("enabled"):
            return {"state": "disabled", "last_frame_at": None, "last_error": "", "fps": 0.0}
        worker = self.get_worker(int(camera["id"]))
        if worker is None:
            return {
                "state": "offline" if self.start_workers else "inactive",
                "last_frame_at": None,
                "last_error": "",
                "fps": 0.0,
            }
        return worker.status()
