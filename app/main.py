"""FastAPI-Backend und API für WildWacht."""
from __future__ import annotations

import asyncio
import base64
import csv
import hmac
import io
import json
import logging
import os
import shutil
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from .ai import AIWorker, AIService, RetentionWorker
from .camera import CameraManager, test_rtsp
from .config import APP_NAME, APP_VERSION, Settings, load_settings
from .db import Database, NOTIFY_CATEGORIES_ALLOWED, now_iso
from .notify import NotificationError, NotificationService, NotificationWorker
from .species import CATEGORY_LABELS, SPECIES_OPTIONS
from .storage import media_file, unlink_event_files

log = logging.getLogger("wildwacht")


# ── Pydantic-Schemas ─────────────────────────────────────────────────────────
def _validate_rtsp_url(value: str) -> str:
    value = (value or "").strip()
    parsed = urlparse(value)
    if parsed.scheme.lower() not in {"rtsp", "rtsps", "http", "https"} or not parsed.netloc:
        raise ValueError(
            "RTSP-URL erwartet, z. B. rtsp://benutzer:passwort@192.168.1.50:554/stream1"
        )
    return value


class MotionZone(BaseModel):
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    w: float = Field(gt=0.0, le=1.0)
    h: float = Field(gt=0.0, le=1.0)


class CameraCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    location: str = Field(default="", max_length=120)
    rtsp_url: str = Field(min_length=8, max_length=1000)
    enabled: bool = True
    motion_sensitivity: float = Field(default=0.0015, ge=0.00005, le=1.0)
    night_sensitivity: float | None = Field(default=None, ge=0.00005, le=1.0)
    cooldown_seconds: int = Field(default=20, ge=0, le=3600)
    night_cooldown_seconds: int | None = Field(default=None, ge=0, le=3600)
    motion_zones: list[MotionZone] = Field(default_factory=list, max_length=20)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name darf nicht leer sein")
        return value

    @field_validator("rtsp_url")
    @classmethod
    def _url(cls, value: str) -> str:
        return _validate_rtsp_url(value)


class CameraUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    location: str | None = Field(default=None, max_length=120)
    rtsp_url: str | None = Field(default=None, min_length=8, max_length=1000)
    enabled: bool | None = None
    motion_sensitivity: float | None = Field(default=None, ge=0.00005, le=1.0)
    night_sensitivity: float | None = Field(default=None, ge=0.00005, le=1.0)
    cooldown_seconds: int | None = Field(default=None, ge=0, le=3600)
    night_cooldown_seconds: int | None = Field(default=None, ge=0, le=3600)
    motion_zones: list[MotionZone] | None = Field(default=None, max_length=20)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("Name darf nicht leer sein")
        return value

    @field_validator("rtsp_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return _validate_rtsp_url(value) if value is not None else value


class CameraTestRequest(BaseModel):
    rtsp_url: str = Field(min_length=8, max_length=1000)

    @field_validator("rtsp_url")
    @classmethod
    def _url(cls, value: str) -> str:
        return _validate_rtsp_url(value)


class EventUpdate(BaseModel):
    reviewed: bool | None = None
    false_positive: bool | None = None
    manual_override: bool | None = None
    category: Literal["animal", "person", "vehicle", "blank", "unknown"] | None = None
    species_de: str | None = Field(default=None, max_length=120)
    species_en: str | None = Field(default=None, max_length=120)
    scientific_name: str | None = Field(default=None, max_length=160)


class SettingsUpdate(BaseModel):
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    clip_enabled: bool | None = None
    clip_seconds: int | None = Field(default=None, ge=1, le=60)
    clip_preroll_seconds: int | None = Field(default=None, ge=0, le=10)
    burst_frames: int | None = Field(default=None, ge=1, le=5)
    burst_interval_ms: int | None = Field(default=None, ge=100, le=5000)
    drop_blank_events: bool | None = None
    storage_quota_mb: int | None = Field(default=None, ge=0, le=10_000_000)
    country: str | None = Field(default=None, min_length=3, max_length=3)
    notify_enabled: bool | None = None
    notify_ntfy_server: str | None = Field(default=None, max_length=300)
    notify_ntfy_topic: str | None = Field(default=None, max_length=120)
    notify_ntfy_token: str | None = Field(default=None, max_length=500)
    notify_public_url: str | None = Field(default=None, max_length=300)
    notify_webhook_url: str | None = Field(default=None, max_length=500)
    notify_webhook_secret: str | None = Field(default=None, max_length=200)
    notify_mqtt_enabled: bool | None = None
    notify_mqtt_host: str | None = Field(default=None, max_length=200)
    notify_mqtt_port: int | None = Field(default=None, ge=1, le=65535)
    notify_mqtt_username: str | None = Field(default=None, max_length=120)
    notify_mqtt_password: str | None = Field(default=None, max_length=200)
    notify_mqtt_prefix: str | None = Field(default=None, max_length=80)
    notify_mqtt_discovery_prefix: str | None = Field(default=None, max_length=80)
    notify_mqtt_discovery: bool | None = None
    notify_categories: str | None = Field(default=None, max_length=100)
    notify_species: str | None = Field(default=None, max_length=500)
    notify_min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("country")
    @classmethod
    def _country(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip().upper()
        if len(value) != 3 or not value.isalpha():
            raise ValueError("Ländercode als ISO-3166-1-alpha-3 erwartet, z. B. DEU")
        return value

    @field_validator("notify_ntfy_server", "notify_public_url", "notify_webhook_url")
    @classmethod
    def _optional_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            return ""
        parsed = urlparse(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("URL muss mit http:// oder https:// beginnen")
        return value.rstrip("/") if not value.endswith("/") else value.rstrip("/")

    @field_validator("notify_categories")
    @classmethod
    def _notify_categories(cls, value: str | None) -> str | None:
        if value is None:
            return value
        parts = [p.strip().lower() for p in value.split(",") if p.strip()]
        invalid = [p for p in parts if p not in NOTIFY_CATEGORIES_ALLOWED]
        if invalid:
            raise ValueError(f"Unbekannte Kategorien: {', '.join(invalid)}")
        if not parts:
            raise ValueError("Mindestens eine Kategorie auswählen")
        return ",".join(dict.fromkeys(parts))


# ── Serialisierung ───────────────────────────────────────────────────────────
def serialize_event(event: dict) -> dict:
    data = dict(event)
    event_id = data.get("id")
    data["category_label"] = CATEGORY_LABELS.get(data.get("category", ""), data.get("category", ""))
    data["snapshot_url"] = (
        f"/api/events/{event_id}/snapshot.jpg" if data.get("snapshot") else None
    )
    data["clip_url"] = f"/api/events/{event_id}/clip.mp4" if data.get("clip") else None
    frames = data.get("frames") or []
    data["frame_urls"] = [
        f"/api/events/{event_id}/frame/{index}.jpg" for index, _ in enumerate(frames)
    ]
    data.pop("alternatives_raw", None)
    return data


def serialize_camera(camera: dict, manager: CameraManager) -> dict:
    data = dict(camera)
    data["status"] = manager.camera_status(camera)
    data["snapshot_url"] = f"/api/cameras/{camera['id']}/snapshot.jpg"
    data["stream_url"] = f"/api/cameras/{camera['id']}/stream.mjpg"
    return data


def _local_midnight(days_ago: int = 0) -> str:
    local_now = datetime.now().astimezone()
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    midnight = midnight - timedelta(days=days_ago)
    return midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _system_info(app: FastAPI) -> dict:
    settings: Settings = app.state.settings
    db: Database = app.state.db
    try:
        usage = shutil.disk_usage(settings.data_dir)
        disk_total_gb = round(usage.total / (1024**3), 2)
        disk_free_gb = round(usage.free / (1024**3), 2)
        disk_used_percent = round((usage.used / usage.total) * 100, 1) if usage.total else 0.0
    except OSError:
        disk_total_gb = disk_free_gb = disk_used_percent = 0.0

    media_size = 0
    media_files = 0
    try:
        for root, _dirs, files in os.walk(settings.media_dir):
            for name in files:
                path = Path(root) / name
                try:
                    media_size += path.stat().st_size
                    media_files += 1
                except OSError:
                    pass
    except OSError:
        pass
    try:
        db_size = settings.db_path.stat().st_size
    except OSError:
        db_size = 0
    cameras = db.list_cameras()
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "data_dir": str(settings.data_dir),
        "database_size_mb": round(db_size / (1024**2), 2),
        "media_size_mb": round(media_size / (1024**2), 2),
        "media_files": media_files,
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "disk_used_percent": disk_used_percent,
        "uptime_seconds": int(time.time() - getattr(app.state, "started_at", time.time())),
        "cameras_total": len(cameras),
        "ai": app.state.ai.status(),
        "notifications": app.state.notifier.status(),
        "country": db.get_settings()["country"],
        "auth_enabled": bool(settings.auth_user and settings.auth_password),
        "workers": bool(app.state.workers_enabled),
        "paths": {
            "static_dir": str(settings.static_dir),
            "media_dir": str(settings.media_dir),
        },
    }


# ── App-Factory ──────────────────────────────────────────────────────────────
def create_app(
    settings: Settings | None = None,
    *,
    start_workers: bool | None = None,
    ai_service: AIService | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    settings.ensure_dirs()
    db = Database(settings.db_path)
    ai = ai_service or AIService(
        enabled=settings.ai_enabled,
        backend=settings.ai_backend,
        model_name=settings.ai_model,
        model_dir=settings.data_dir / "models",
        country=settings.country,
        mock_species=settings.mock_species,
        mock_confidence=settings.mock_confidence,
    )
    workers_enabled = settings.workers if start_workers is None else bool(start_workers)
    manager = CameraManager(
        db,
        settings.media_dir,
        settings,
        ai_enabled=ai.enabled,
        start_workers=workers_enabled,
    )
    ai_worker = AIWorker(db, ai, settings.media_dir) if workers_enabled else None
    retention = (
        RetentionWorker(db, settings.media_dir, interval=settings.retention_check_interval)
        if workers_enabled
        else None
    )
    notifier = NotificationService(db, manager if workers_enabled else None)
    notify_worker = NotificationWorker(notifier) if workers_enabled else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if workers_enabled:
            manager.start()
            if ai.enabled:
                ai.start_loading()
            if ai_worker:
                ai_worker.start()
            if retention and settings.clean_on_start:
                try:
                    retention.cleanup_once()
                except Exception:  # noqa: BLE001
                    log.exception("Aufräumen beim Start fehlgeschlagen")
            if retention:
                retention.start()
            if notify_worker:
                notify_worker.start()
        try:
            yield
        finally:
            if workers_enabled:
                if notify_worker:
                    notify_worker.stop()
                if retention:
                    retention.stop()
                if ai_worker:
                    ai_worker.stop()
                manager.stop()
                if ai_worker:
                    ai_worker.join(timeout=3)
                if retention:
                    retention.join(timeout=2)
                if notify_worker:
                    notify_worker.join(timeout=3)

    app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.settings = settings
    app.state.db = db
    app.state.ai = ai
    app.state.cameras = manager
    app.state.ai_worker = ai_worker
    app.state.notifier = notifier
    app.state.notify_worker = notify_worker
    app.state.workers_enabled = workers_enabled
    app.state.started_at = time.time()

    # Optionaler HTTP-Basic-Schutz (nur aktiv, wenn Benutzer + Passwort gesetzt sind).
    if settings.auth_user and settings.auth_password:
        expected = base64.b64encode(
            f"{settings.auth_user}:{settings.auth_password}".encode("utf-8")
        ).decode("ascii")

        @app.middleware("http")
        async def basic_auth(request: Request, call_next):
            if request.url.path in {"/health"}:
                return await call_next(request)
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("basic "):
                supplied = auth.split(" ", 1)[1].strip()
                if hmac.compare_digest(supplied, expected):
                    return await call_next(request)
            return JSONResponse(
                status_code=401,
                content={"detail": "Authentifizierung erforderlich"},
                headers={"WWW-Authenticate": 'Basic realm="WildWacht"'},
            )

    # ── Health & Übersicht ────────────────────────────────────────────────
    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "app": APP_NAME,
            "version": APP_VERSION,
            "time": now_iso(),
            "ai": ai.status()["state"],
            "cameras": len(db.list_cameras()),
        }

    @app.get("/api/overview")
    def overview() -> dict:
        cameras = [serialize_camera(c, manager) for c in db.list_cameras()]
        online = sum(1 for cam in cameras if cam["status"]["state"] == "online")
        today = _local_midnight(0)
        week = _local_midnight(6)
        return {
            "cameras_total": len(cameras),
            "cameras_online": online,
            "events_total": db.count_events(),
            "events_today": db.count_events(since=today),
            "species_today": db.count_species(since=today),
            "unreviewed": db.count_unreviewed(),
            "recent_events": [serialize_event(e) for e in db.recent_events(8)],
            "top_species": db.top_species(6),
            "daily": db.daily_counts(week, 7),
            "ai": ai.status(),
            "auth_enabled": bool(settings.auth_user and settings.auth_password),
            "cameras": cameras,
        }

    # ── Kameras ───────────────────────────────────────────────────────────
    @app.get("/api/cameras")
    def list_cameras() -> dict:
        return {"items": [serialize_camera(c, manager) for c in db.list_cameras()]}

    @app.post("/api/cameras", status_code=201)
    def create_camera(payload: CameraCreate) -> dict:
        camera = db.create_camera(**payload.model_dump())
        manager.sync()
        return serialize_camera(camera, manager)

    @app.get("/api/cameras/{camera_id}")
    def get_camera(camera_id: int) -> dict:
        camera = db.get_camera(camera_id)
        if not camera:
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden")
        return serialize_camera(camera, manager)

    @app.patch("/api/cameras/{camera_id}")
    @app.put("/api/cameras/{camera_id}")
    def update_camera(camera_id: int, payload: CameraUpdate) -> dict:
        camera = db.update_camera(camera_id, payload.model_dump(exclude_unset=True))
        if not camera:
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden")
        manager.sync()
        return serialize_camera(camera, manager)

    @app.delete("/api/cameras/{camera_id}")
    def delete_camera(camera_id: int) -> dict:
        if not db.delete_camera(camera_id):
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden")
        manager.sync()
        return {"ok": True}

    @app.post("/api/cameras/test")
    def test_camera_url(payload: CameraTestRequest) -> dict:
        return test_rtsp(payload.rtsp_url, settings.rtsp_timeout_seconds)

    @app.post("/api/cameras/{camera_id}/test")
    def test_existing_camera(camera_id: int, payload: CameraTestRequest | None = None) -> dict:
        camera = db.get_camera(camera_id)
        if not camera:
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden")
        url = payload.rtsp_url if payload else camera["rtsp_url"]
        return test_rtsp(url, settings.rtsp_timeout_seconds)

    @app.get("/api/cameras/{camera_id}/snapshot.jpg")
    def camera_snapshot(camera_id: int) -> Response:
        if not db.get_camera(camera_id):
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden")
        jpeg = manager.latest_jpeg(camera_id)
        if not jpeg:
            raise HTTPException(status_code=404, detail="Noch kein Kamerabild verfügbar")
        return Response(
            content=jpeg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/cameras/{camera_id}/stream.mjpg")
    def camera_stream(camera_id: int):
        if not db.get_camera(camera_id):
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden")

        async def generator():
            boundary = b"--wildwachtframe"
            try:
                while True:
                    jpeg = manager.latest_jpeg(camera_id)
                    if jpeg:
                        yield (
                            boundary
                            + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(jpeg)).encode()
                            + b"\r\n\r\n"
                            + jpeg
                            + b"\r\n"
                        )
                    await asyncio.sleep(0.2)
            except asyncio.CancelledError:
                return

        return StreamingResponse(
            generator(),
            media_type="multipart/x-mixed-replace; boundary=wildwachtframe",
            headers={"Cache-Control": "no-store"},
        )

    # ── Ereignisse ────────────────────────────────────────────────────────
    @app.get("/api/events")
    def list_events(
        camera_id: int | None = None,
        category: str | None = None,
        species: str | None = None,
        reviewed: bool | None = None,
        false_positive: bool | None = None,
        q: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        items, total = db.list_events(
            camera_id=camera_id,
            category=category,
            species=species,
            reviewed=reviewed,
            false_positive=false_positive,
            q=q,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )
        return {
            "items": [serialize_event(item) for item in items],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/events/export.csv")
    def export_events(
        camera_id: int | None = None,
        category: str | None = None,
        species: str | None = None,
        reviewed: bool | None = None,
        false_positive: bool | None = None,
        q: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> Response:
        items, _total = db.list_events(
            camera_id=camera_id,
            category=category,
            species=species,
            reviewed=reviewed,
            false_positive=false_positive,
            q=q,
            since=since,
            until=until,
            limit=500,
            offset=0,
        )
        buffer = io.StringIO()
        buffer.write("\ufeff")
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(
            [
                "ID",
                "Zeit (UTC)",
                "Kamera",
                "Kategorie",
                "Art",
                "Art (EN)",
                "Lateinischer Name",
                "Konfidenz",
                "KI-Status",
                "Geprüft",
                "Fehlalarm",
                "Clip",
            ]
        )
        for event in items:
            writer.writerow(
                [
                    event["id"],
                    event["started_at"],
                    event["camera_name"],
                    CATEGORY_LABELS.get(event["category"], event["category"]),
                    event["species_de"],
                    event["species_en"],
                    event["scientific_name"],
                    f"{float(event['confidence']):.2f}",
                    event["ai_status"],
                    "ja" if event["reviewed"] else "nein",
                    "ja" if event["false_positive"] else "nein",
                    "ja" if event["clip"] else "nein",
                ]
            )
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="wildwacht-ereignisse.csv"'
            },
        )

    @app.get("/api/events/{event_id}")
    def get_event(event_id: int) -> dict:
        event = db.get_event(event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
        return serialize_event(event)

    @app.patch("/api/events/{event_id}")
    def update_event(event_id: int, payload: EventUpdate) -> dict:
        updates = payload.model_dump(exclude_unset=True)
        if updates.get("false_positive") is True and "reviewed" not in updates:
            updates["reviewed"] = True
        manual_keys = {"category", "species_de", "species_en", "scientific_name"}
        if manual_keys.intersection(updates) and "manual_override" not in updates:
            updates["manual_override"] = True
        event = db.update_event_review(event_id, updates)
        if not event:
            raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
        return serialize_event(event)

    @app.delete("/api/events/{event_id}")
    def delete_event(event_id: int) -> dict:
        event = db.delete_event(event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
        unlink_event_files(settings.media_dir, event)
        return {"ok": True}

    @app.post("/api/events/{event_id}/notify")
    def notify_event(event_id: int) -> dict:
        if not db.get_event(event_id):
            raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
        try:
            result = notifier.notify_event(event_id)
        except NotificationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        updated = db.get_event(event_id)
        return {
            "ok": bool(result.get("ok")),
            "results": result.get("results", []),
            "event": serialize_event(updated) if updated else None,
        }

    @app.get("/api/events/{event_id}/snapshot.jpg")
    def event_snapshot(event_id: int) -> FileResponse:
        event = db.get_event(event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
        path = media_file(settings.media_dir, event.get("snapshot") or "")
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail="Snapshot nicht gefunden")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/events/{event_id}/clip.mp4")
    def event_clip(event_id: int) -> FileResponse:
        event = db.get_event(event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
        path = media_file(settings.media_dir, event.get("clip") or "")
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail="Clip nicht gefunden")
        return FileResponse(path, media_type="video/mp4")

    @app.get("/api/events/{event_id}/frame/{index}.jpg")
    def event_frame(event_id: int, index: int) -> FileResponse:
        event = db.get_event(event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
        frames = event.get("frames") or []
        if index < 0 or index >= len(frames):
            raise HTTPException(status_code=404, detail="Frame nicht gefunden")
        path = media_file(settings.media_dir, str(frames[index]))
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail="Frame nicht gefunden")
        return FileResponse(path, media_type="image/jpeg")

    # ── Arten ─────────────────────────────────────────────────────────────
    @app.get("/api/species")
    def list_species() -> dict:
        items = db.species_summary()
        for item in items:
            item["category_label"] = CATEGORY_LABELS.get(
                item.get("category", ""), item.get("category", "")
            )
        animals = [i for i in items if i.get("category") == "animal" and i.get("species_de")]
        return {
            "items": items,
            "species_total": len(animals),
            "events_total": sum(int(i["count"]) for i in items),
        }

    @app.get("/api/species/options")
    def species_options() -> dict:
        known: dict[tuple[str, str], dict] = {}
        for option in SPECIES_OPTIONS:
            key = (option["species_de"], option["category"])
            known[key] = dict(option)
        for item in db.species_summary():
            key = (item["species_de"], item["category"])
            if key not in known:
                known[key] = {
                    "species_de": item["species_de"],
                    "species_en": item.get("species_en") or "",
                    "scientific_name": item.get("scientific_name") or "",
                    "category": item.get("category") or "animal",
                }
        items = sorted(
            known.values(),
            key=lambda x: (x["category"] != "animal", x["species_de"].lower()),
        )
        return {"items": items}

    @app.get("/api/species/detail")
    def species_detail(name: str = Query(min_length=1, max_length=120), category: str | None = None) -> dict:
        detail = db.species_detail(name, category)
        if not detail:
            raise HTTPException(status_code=404, detail="Art nicht gefunden")
        detail["category_label"] = CATEGORY_LABELS.get(
            detail.get("category", ""), detail.get("category", "")
        )
        detail["events"] = [serialize_event(e) for e in detail.get("events", [])]
        if detail.get("best_event"):
            detail["best_event"] = serialize_event(detail["best_event"])
        return detail

    # ── Einstellungen & System ────────────────────────────────────────────
    @app.get("/api/settings")
    def get_settings() -> dict:
        return {"settings": db.get_settings()}

    @app.put("/api/settings")
    def update_settings(payload: SettingsUpdate) -> dict:
        updates = payload.model_dump(exclude_unset=True)
        updated = db.set_settings(updates)
        if "country" in updates and updates["country"]:
            ai.country = updated["country"]
        return {"settings": updated}

    @app.get("/api/system")
    def system() -> dict:
        return _system_info(app)

    @app.get("/api/ai/status")
    def ai_status() -> dict:
        info = ai.status()
        info["pending"] = len(db.pending_events(limit=1000))
        return info

    @app.post("/api/ai/retry")
    def ai_retry() -> dict:
        info = ai.reload()
        info["pending"] = len(db.pending_events(limit=1000))
        return info

    # ── Benachrichtigungen ────────────────────────────────────────────────
    @app.get("/api/notify/status")
    def notify_status() -> dict:
        return notifier.status()

    @app.post("/api/notify/test")
    def notify_test(payload: dict[str, Any] | None = None) -> dict:
        merged = dict(db.get_settings())
        if isinstance(payload, dict):
            for key, value in payload.items():
                if key.startswith("notify_") and key in merged:
                    if isinstance(value, bool):
                        merged[key] = value
                    else:
                        merged[key] = str(value)
            if "notify_min_confidence" in payload:
                try:
                    merged["notify_min_confidence"] = float(
                        payload["notify_min_confidence"]
                    )
                except (TypeError, ValueError):
                    pass
            if "notify_mqtt_port" in payload:
                try:
                    merged["notify_mqtt_port"] = int(payload["notify_mqtt_port"])
                except (TypeError, ValueError):
                    pass
            if "notify_mqtt_discovery" in payload:
                merged["notify_mqtt_discovery"] = bool(payload["notify_mqtt_discovery"])
        results = notifier.test_channels(merged)
        return {"results": results, "ok": any(r.get("ok") for r in results)}

    # ── Frontend ausliefern ───────────────────────────────────────────────
    static_dir: Path = settings.static_dir
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/favicon.svg")
    def favicon():
        fav = static_dir / "favicon.svg"
        if fav.exists():
            return FileResponse(fav, media_type="image/svg+xml")
        raise HTTPException(status_code=404, detail="Favicon nicht gefunden")

    @app.get("/favicon.ico")
    def favicon_ico():
        for candidate, media_type in (
            (static_dir / "favicon.ico", "image/x-icon"),
            (static_dir / "icons" / "icon-192.png", "image/png"),
        ):
            if candidate.exists():
                return FileResponse(candidate, media_type=media_type)
        raise HTTPException(status_code=404, detail="Favicon nicht gefunden")

    @app.get("/manifest.webmanifest")
    def manifest():
        path = static_dir / "manifest.webmanifest"
        if path.exists():
            return FileResponse(path, media_type="application/manifest+json")
        raise HTTPException(status_code=404, detail="Manifest nicht gefunden")

    @app.get("/sw.js")
    def service_worker():
        path = static_dir / "sw.js"
        if path.exists():
            return FileResponse(
                path,
                media_type="application/javascript",
                headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
            )
        raise HTTPException(status_code=404, detail="Service Worker nicht gefunden")

    @app.get("/icons/{filename}")
    def pwa_icon(filename: str):
        if "/" in filename or ".." in filename:
            raise HTTPException(status_code=404, detail="Icon nicht gefunden")
        path = static_dir / "icons" / filename
        if path.exists() and path.is_file():
            media = "image/png" if filename.endswith(".png") else "image/svg+xml"
            return FileResponse(path, media_type=media)
        raise HTTPException(status_code=404, detail="Icon nicht gefunden")

    @app.get("/{full_path:path}")
    def frontend(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="API-Endpunkt nicht gefunden")
        index_file = static_dir / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return JSONResponse(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "message": "Frontend ist noch nicht gebaut (cd web && npm ci && npm run build).",
                "health": "/health",
                "api": "/api/overview",
            }
        )

    return app


def app_factory() -> FastAPI:
    """Einstiegspunkt für uvicorn --factory (vermeidet Seiteneffekte beim Import)."""
    return create_app()

