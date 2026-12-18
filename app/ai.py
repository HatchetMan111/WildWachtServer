"""KI-Klassifikation: SpeciesNet (Deutschland-Geofencing) und Mock für Tests."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .db import Database, now_iso
from .species import (
    category_from_detection_label,
    german_name,
    parse_taxonomy_class,
    species_label_for_event,
)
from .storage import media_file, unlink_event_files
from .ai_onnx import OnnxSpeciesNetBackend

log = logging.getLogger("wildwacht.ai")


class AIError(RuntimeError):
    """Fehler bei der KI-Verarbeitung."""


def _result(
    *,
    category: str,
    species_en: str,
    species_de: str,
    scientific_name: str = "",
    confidence: float = 0.0,
    alternatives: list[dict] | None = None,
    raw: Any = None,
) -> dict:
    return {
        "category": category,
        "species_en": species_en,
        "species_de": species_de,
        "scientific_name": scientific_name,
        "confidence": round(float(confidence), 4),
        "alternatives": alternatives or [],
        "raw": raw,
    }


def parse_speciesnet_predictions(data: dict) -> dict:
    """Parst die Ausgabe des SpeciesNet-Ensembles (run_model-Format)."""
    if isinstance(data, dict):
        predictions = data.get("predictions")
    else:
        predictions = None
    if not predictions and isinstance(data, list):
        predictions = data
    if not predictions:
        raise AIError("SpeciesNet lieferte keine Vorhersage")
    prediction = predictions[0] if isinstance(predictions[0], dict) else {}
    failures = prediction.get("failures") or []
    detections = prediction.get("detections") or []
    if not detections:
        if failures:
            raise AIError(f"SpeciesNet-Teilfehler: {', '.join(map(str, failures))}")
        return _result(category="blank", species_en="", species_de="Leer", raw=prediction)

    def detection_score(det: dict) -> float:
        proc = det.get("processed_classification") or {}
        if isinstance(proc.get("score"), (int, float)):
            return float(proc["score"])
        raw_cls = det.get("raw_classifications") or {}
        scores = raw_cls.get("scores") or []
        if scores:
            return float(scores[0])
        return float(det.get("conf") or 0.0)

    det = max(detections, key=detection_score)
    label = str(det.get("label") or "").lower()
    category = category_from_detection_label(label)
    proc = det.get("processed_classification") or {}
    raw_cls = det.get("raw_classifications") or {}

    class_str = str(proc.get("class") or "")
    score = proc.get("score")
    if score is None:
        classes = raw_cls.get("classes") or []
        scores = raw_cls.get("scores") or []
        if classes:
            class_str = str(classes[0])
            score = scores[0] if scores else det.get("conf") or 0.0
        else:
            score = det.get("conf") or 0.0
    parsed = parse_taxonomy_class(class_str)
    common = parsed["common_name"]
    scientific = parsed["scientific_name"]
    if category == "unknown" and label:
        category = category_from_detection_label(label)

    if category == "person":
        return _result(
            category="person",
            species_en="human",
            species_de="Mensch",
            scientific_name="Homo sapiens",
            confidence=score,
            alternatives=[],
            raw=prediction,
        )
    if category == "vehicle":
        return _result(
            category="vehicle",
            species_en="vehicle",
            species_de="Fahrzeug",
            confidence=score,
            alternatives=[],
            raw=prediction,
        )
    if category == "unknown" and not detections:
        category = "blank"
    if category == "animal" and common.lower() == "blank":
        category = "blank"

    alternatives: list[dict] = []
    classes = raw_cls.get("classes") or []
    scores = raw_cls.get("scores") or []
    for cls_value, cls_score in list(zip(classes, scores))[:5]:
        alt = parse_taxonomy_class(str(cls_value))
        common_alt = alt["common_name"]
        if not common_alt or common_alt.lower() in {"animal", "blank", "human", "vehicle"}:
            continue
        alternatives.append(
            {
                "species_en": common_alt,
                "species_de": german_name(common_alt, "animal"),
                "scientific_name": alt["scientific_name"],
                "confidence": round(float(cls_score), 4),
            }
        )

    species_en, species_de = species_label_for_event(
        common, scientific, category, class_str
    )
    return _result(
        category=category,
        species_en=species_en,
        species_de=species_de,
        scientific_name=scientific,
        confidence=score,
        alternatives=alternatives,
        raw=prediction,
    )


class MockBackend:
    """Deterministischer Klassifikator für Tests und Demo ohne Modell."""

    name = "mock"

    def __init__(
        self,
        common_name: str = "Red fox",
        confidence: float = 0.92,
        category: str = "animal",
    ):
        self.common_name = common_name
        self.confidence = float(confidence)
        self.category = category

    def load(self) -> None:
        return None

    def predict(self, image_path: str, country: str | None = None) -> dict:
        category = self.category
        if self.common_name.lower() in {"human", "person", "mensch"}:
            category = "person"
        elif self.common_name.lower() in {"vehicle", "fahrzeug"}:
            category = "vehicle"
        species_en, species_de = species_label_for_event(
            self.common_name, "", category, ""
        )
        alternatives = []
        if category == "animal" and self.common_name.lower() == "red fox":
            alternatives = [
                {
                    "species_en": "Red fox",
                    "species_de": "Rotfuchs",
                    "scientific_name": "Vulpes vulpes",
                    "confidence": self.confidence,
                },
                {
                    "species_en": "Red fox",
                    "species_de": "Rotfuchs",
                    "scientific_name": "Vulpes vulpes",
                    "confidence": 0.71,
                },
            ]
        return _result(
            category=category,
            species_en=species_en,
            species_de=species_de,
            scientific_name="",
            confidence=self.confidence,
            alternatives=alternatives,
            raw={"mock": True, "common_name": self.common_name, "country": country},
        )


class SpeciesNetBackend:
    """Lädt das SpeciesNet-Paket (MegaDetector + Klassifikator + Geofencing)."""

    name = "speciesnet"

    def __init__(self, model_name: str = ""):
        self.model_name = model_name
        self._model = None
        self.loaded_model = ""

    def reset(self) -> None:
        self._model = None
        self.loaded_model = ""

    def load(self) -> None:
        import os

        try:
            import torch

            try:
                torch.set_num_threads(
                    max(1, int(os.environ.get("WILDWACHT_TORCH_THREADS", "2")))
                )
            except Exception:  # pragma: no cover - nur Optimierung
                pass
        except Exception:  # pragma: no cover - SpeciesNet prüft torch selbst
            pass
        from speciesnet import DEFAULT_MODEL, SpeciesNet

        model_name = self.model_name or DEFAULT_MODEL
        log.info("Lade SpeciesNet-Modell %s (kann beim ersten Mal herunterladen) …", model_name)
        self._model = SpeciesNet(
            model_name,
            components="all",
            geofence=True,
            multiprocessing=False,
        )
        self.loaded_model = model_name
        log.info("SpeciesNet-Modell geladen.")

    def predict(self, image_path: str, country: str | None = None) -> dict:
        if self._model is None:
            raise AIError("SpeciesNet-Modell ist nicht geladen")
        kwargs: dict[str, Any] = {
            "filepaths": [str(image_path)],
            "run_mode": "single_thread",
            "progress_bars": False,
        }
        if country and len(country) == 3 and country.isalpha():
            kwargs["country"] = country.upper()
        try:
            data = self._model.predict(**kwargs)
        except Exception as exc:  # Modellfehler klar weiterreichen
            raise AIError(f"SpeciesNet-Fehler: {exc}") from exc
        if not data:
            raise AIError("SpeciesNet lieferte kein Ergebnis")
        return parse_speciesnet_predictions(data)


class AIService:
    """Verwaltet Laden und Status des Klassifikators."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        backend: str = "speciesnet",
        model_name: str = "",
        model_dir: Path | str | None = None,
        country: str = "DEU",
        mock_species: str = "Red fox",
        mock_confidence: float = 0.92,
        autoload: bool = False,
    ):
        self.enabled = bool(enabled)
        self.backend_name = backend if self.enabled else "none"
        self.country = country or "DEU"
        self._lock = threading.RLock()
        self._loaded_at: str | None = None
        self._message = "KI deaktiviert" if not self.enabled else "Noch nicht geladen"
        self._state = "disabled" if not self.enabled else "idle"
        self._backend: MockBackend | SpeciesNetBackend | OnnxSpeciesNetBackend | None = None
        if self.enabled:
            if backend == "mock":
                self._backend = MockBackend(mock_species, mock_confidence)
            elif backend in {"speciesnet", "torch"}:
                self._backend = SpeciesNetBackend(model_name)
                self.backend_name = "speciesnet"
            else:
                self._backend = OnnxSpeciesNetBackend(model_name, model_dir=model_dir)
                self.backend_name = self._backend.name
        if autoload and self.enabled:
            self.start_loading()

    def status(self) -> dict:
        with self._lock:
            backend_name = self._backend.name if self._backend else self.backend_name
            model = ""
            if isinstance(self._backend, (SpeciesNetBackend, OnnxSpeciesNetBackend)):
                model = self._backend.loaded_model or self._backend.model_name
            return {
                "enabled": self.enabled,
                "state": self._state,
                "message": self._message,
                "backend": backend_name,
                "model": model,
                "country": self.country,
                "loaded_at": self._loaded_at,
            }

    def start_loading(self) -> None:
        if not self.enabled or self._backend is None:
            return
        with self._lock:
            if self._state in {"loading", "ready"}:
                return
            self._state = "loading"
            self._message = "Modell wird geladen (erster Start lädt Modellgewichte herunter) …"
        thread = threading.Thread(
            target=self._load_background, name="wildwacht-ai-load", daemon=True
        )
        thread.start()

    def _load_background(self) -> None:
        try:
            assert self._backend is not None
            self._backend.load()
        except Exception as exc:  # noqa: BLE001 - Status für UI sichtbar machen
            log.exception("KI-Modell konnte nicht geladen werden")
            with self._lock:
                self._state = "error"
                self._message = f"{type(exc).__name__}: {exc}"[:600]
            return
        with self._lock:
            self._state = "ready"
            self._message = "Modell geladen"
            self._loaded_at = now_iso()

    def reload(self) -> dict:
        """Setzt ein fehlgeschlagenes Modell zurück und lädt es erneut."""
        if self.enabled and self._backend is not None and self.status()["state"] == "error":
            reset = getattr(self._backend, "reset", None)
            if callable(reset):
                reset()
            with self._lock:
                self._state = "idle"
                self._message = "Neu laden …"
                self._loaded_at = None
            self.start_loading()
        return self.status()

    def wait_until_ready(self, timeout: float = 5.0) -> bool:
        """Wartet (für Tests) kurz darauf, dass ein Mock-Backend geladen ist."""
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.status()["state"] == "ready":
                return True
            if self.status()["state"] in {"error", "disabled"}:
                return False
            time.sleep(0.02)
        return self.status()["state"] == "ready"

    def analyze(self, image_path: str, country: str | None = None) -> dict:
        if not self.enabled or self._backend is None:
            raise AIError("KI ist deaktiviert")
        state_info = self.status()
        if state_info["state"] == "error":
            raise AIError(state_info["message"] or "KI-Modell nicht verfügbar")
        if state_info["state"] in {"idle", "loading"}:
            raise AIError("KI-Modell lädt noch")
        return self._backend.predict(
            image_path, country=country or self.country
        )


class AIWorker(threading.Thread):
    """Holt ausstehende Ereignisse aus der DB und klassifiziert sie."""

    def __init__(
        self,
        db: Database,
        ai: AIService,
        media_dir: Path,
        *,
        poll_interval: float = 1.0,
        stop_event: threading.Event | None = None,
    ):
        super().__init__(name="wildwacht-ai-worker", daemon=True)
        self.db = db
        self.ai = ai
        self.media_dir = Path(media_dir)
        self.poll_interval = poll_interval
        self._stop_event = stop_event or threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                processed = self.process_once()
            except Exception:  # noqa: BLE001 - Worker darf nicht sterben
                log.exception("Fehler im KI-Worker")
                processed = False
            if not processed:
                self._stop_event.wait(self.poll_interval)

    @staticmethod
    def _result_rank(result: dict) -> tuple[int, float]:
        category = result.get("category") or "unknown"
        rank = {
            "animal": 4,
            "person": 3,
            "vehicle": 3,
            "unknown": 2,
            "blank": 1,
        }.get(category, 0)
        return rank, float(result.get("confidence") or 0.0)

    def purge_old_blanks(self) -> int:
        """Löscht Leer-Ereignisse nach Ablauf der Aufnahme-Gnadenfrist."""
        settings = self.db.get_settings()
        if not settings.get("drop_blank_events"):
            return 0
        grace_seconds = (
            int(settings.get("clip_seconds") or 8)
            + int(settings.get("clip_preroll_seconds") or 0)
            + 15
            if settings.get("clip_enabled")
            else 5
        )
        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=grace_seconds)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        removed = 0
        for event in self.db.blank_events_before(cutoff):
            deleted = self.db.delete_event(int(event["id"]))
            if deleted:
                unlink_event_files(self.media_dir, deleted)
                removed += 1
        return removed

    def process_once(self) -> bool:
        self.purge_old_blanks()
        if not self.ai.enabled or self.ai.status()["state"] != "ready":
            return False
        pending = self.db.pending_events(limit=1)
        if not pending:
            return False
        event = pending[0]
        settings = self.db.get_settings()
        snapshot_rel = event.get("snapshot") or ""
        candidates: list[tuple[str, Path]] = []
        seen: set[str] = set()
        for rel in event.get("frames") or []:
            rel = str(rel or "")
            if not rel or rel in seen:
                continue
            path = media_file(self.media_dir, rel)
            if path is not None and path.exists():
                candidates.append((rel, path))
                seen.add(rel)
        if not candidates and snapshot_rel:
            path = media_file(self.media_dir, snapshot_rel)
            if path is not None and path.exists():
                candidates.append((snapshot_rel, path))
        try:
            if not candidates:
                raise AIError("Snapshot fehlt")
            best_result: dict | None = None
            best_rel = ""
            best_rank: tuple[int, float] | None = None
            last_error: Exception | None = None
            for rel, path in candidates[:5]:
                try:
                    result = self.ai.analyze(str(path), country=settings["country"])
                except Exception as exc:  # noqa: BLE001 - nächstes Frame probieren
                    last_error = exc
                    log.warning(
                        "KI-Analyse für Ereignis %s (Frame %s) fehlgeschlagen: %s",
                        event["id"],
                        rel,
                        exc,
                    )
                    continue
                rank = self._result_rank(result)
                if best_rank is None or rank > best_rank:
                    best_rank = rank
                    best_result = result
                    best_rel = rel
            if best_result is None:
                raise last_error or AIError("Keine analysierbare Aufnahme")
            self.db.update_event_ai(
                event["id"],
                category=best_result["category"],
                species_en=best_result["species_en"],
                species_de=best_result["species_de"],
                scientific_name=best_result.get("scientific_name", ""),
                confidence=best_result.get("confidence", 0.0),
                alternatives=best_result.get("alternatives", []),
                ai_status="analyzed",
                ai_error="",
            )
            if best_rel and best_rel != snapshot_rel:
                self.db.set_event_snapshot(int(event["id"]), best_rel)
        except Exception as exc:  # noqa: BLE001 - Ereignis als Fehler markieren
            log.warning("KI-Analyse für Ereignis %s fehlgeschlagen: %s", event["id"], exc)
            self.db.update_event_ai(
                event["id"],
                category="unknown",
                species_en="",
                species_de="Unbekannt",
                scientific_name="",
                confidence=0.0,
                alternatives=[],
                ai_status="error",
                ai_error=str(exc)[:500],
            )
        return True


class RetentionWorker(threading.Thread):
    """Löscht Ereignisse älter als retention_days inklusive Mediendateien."""

    def __init__(
        self,
        db: Database,
        media_dir: Path,
        *,
        interval: int = 3600,
        stop_event: threading.Event | None = None,
    ):
        super().__init__(name="wildwacht-retention", daemon=True)
        self.db = db
        self.media_dir = Path(media_dir)
        self.interval = max(60, int(interval))
        self._stop_event = stop_event or threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.cleanup_once()
            except Exception:  # noqa: BLE001
                log.exception("Fehler beim Aufräumen alter Ereignisse")
            self._stop_event.wait(self.interval)

    def cleanup_once(self) -> int:
        settings = self.db.get_settings()
        removed = cleanup_old_events(
            self.db, self.media_dir, int(settings["retention_days"])
        )
        removed += cleanup_by_quota(
            self.db, self.media_dir, int(settings.get("storage_quota_mb") or 0)
        )
        return removed


def media_dir_size(media_dir: Path) -> int:
    total = 0
    try:
        for path in Path(media_dir).rglob("*"):
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def cleanup_by_quota(db: Database, media_dir: Path, quota_mb: int) -> int:
    """Löscht die ältesten Ereignisse, bis das Medien-Limit eingehalten ist."""
    quota_mb = int(quota_mb or 0)
    if quota_mb <= 0:
        return 0
    limit_bytes = quota_mb * 1024 * 1024
    size = media_dir_size(media_dir)
    if size <= limit_bytes:
        return 0
    removed = 0
    for event in db.oldest_events(limit=500):
        if size <= limit_bytes:
            break
        deleted = db.delete_event(int(event["id"]))
        if deleted:
            size -= unlink_event_files(media_dir, deleted)
            removed += 1
    return removed


def cleanup_old_events(db: Database, media_dir: Path, retention_days: int) -> int:
    retention_days = max(1, int(retention_days))
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    cutoff_iso = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")
    old_events = db.cleanup_events(cutoff_iso)
    for event in old_events:
        unlink_event_files(media_dir, event)
    return len(old_events)
