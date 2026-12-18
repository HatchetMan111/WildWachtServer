from datetime import datetime, timedelta, timezone

import numpy as np

from app.ai import AIWorker, AIService, cleanup_old_events
from app.camera import CameraWorker
from app.config import Settings
from app.db import Database


def _write_jpeg(path):
    import cv2

    image = np.zeros((60, 80, 3), dtype=np.uint8)
    image[:] = (40, 150, 60)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded.tobytes())


def test_mock_ai_service_analyzes_after_loading(settings, tmp_path):
    service = AIService(
        enabled=True, backend="mock", mock_species="Red fox", mock_confidence=0.91
    )
    assert service.status()["state"] == "idle"
    service.start_loading()
    assert service.wait_until_ready(2.0) is True
    assert service.status()["state"] == "ready"
    image = tmp_path / "image.jpg"
    _write_jpeg(image)
    result = service.analyze(str(image), country="DEU")
    assert result["category"] == "animal"
    assert result["species_de"] == "Rotfuchs"
    assert result["confidence"] == 0.91


def test_ai_service_disabled(settings):
    service = AIService(enabled=False, backend="mock")
    assert service.status()["state"] == "disabled"
    assert service.enabled is False


def test_ai_worker_updates_pending_event(settings, tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    media = tmp_path / "media"
    (media / "events" / "1").mkdir(parents=True)
    snapshot_rel = "events/1/test.jpg"
    _write_jpeg(media / snapshot_rel)
    event = db.create_event(
        camera_id=1,
        camera_name="Garten",
        started_at="2026-12-17T10:00:00Z",
        snapshot=snapshot_rel,
        motion_score=0.02,
        ai_status="pending",
    )
    service = AIService(enabled=True, backend="mock", mock_species="European roe deer")
    service.start_loading()
    assert service.wait_until_ready(2.0)
    worker = AIWorker(db, service, media)
    assert worker.process_once() is True
    updated = db.get_event(event["id"])
    assert updated["ai_status"] == "analyzed"
    assert updated["species_de"] == "Reh"
    assert updated["category"] == "animal"
    assert updated["confidence"] > 0
    assert worker.process_once() is False  # nichts mehr offen


def test_ai_worker_marks_error_when_snapshot_missing(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    media = tmp_path / "media"
    media.mkdir()
    event = db.create_event(
        camera_id=1,
        camera_name="Garten",
        started_at="2026-12-17T10:00:00Z",
        snapshot="events/1/fehlt.jpg",
        motion_score=0.02,
        ai_status="pending",
    )
    service = AIService(enabled=True, backend="mock")
    service.start_loading()
    assert service.wait_until_ready(2.0)
    worker = AIWorker(db, service, media)
    assert worker.process_once() is True
    updated = db.get_event(event["id"])
    assert updated["ai_status"] == "error"
    assert updated["species_de"] == "Unbekannt"
    assert "Snapshot fehlt" in updated["ai_error"]


def test_cleanup_old_events_removes_files(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    media = tmp_path / "media"
    old_rel = "events/1/old.jpg"
    new_rel = "events/1/new.jpg"
    for rel in (old_rel, new_rel):
        (media / rel).parent.mkdir(parents=True, exist_ok=True)
        (media / rel).write_bytes(b"x")
    old_time = (datetime.now(timezone.utc) - timedelta(days=40)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    new_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_event = db.create_event(
        camera_id=1,
        camera_name="Garten",
        started_at=old_time,
        snapshot=old_rel,
        motion_score=0.01,
        ai_status="disabled",
    )
    new_event = db.create_event(
        camera_id=1,
        camera_name="Garten",
        started_at=new_time,
        snapshot=new_rel,
        motion_score=0.01,
        ai_status="disabled",
    )
    removed = cleanup_old_events(db, media, 30)
    assert removed == 1
    assert db.get_event(old_event["id"]) is None
    assert db.get_event(new_event["id"]) is not None
    assert not (media / old_rel).exists()
    assert (media / new_rel).exists()


class _FakeManager:
    def __init__(self, db, media_dir, settings, ai_enabled=False):
        self.db = db
        self.media_dir = media_dir
        self.settings = settings
        self.ai_enabled = ai_enabled


def test_camera_worker_creates_event_on_motion(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        media_dir=tmp_path / "media",
        static_dir=tmp_path / "static",
        workers=False,
        ai_enabled=False,
        motion_check_interval=1,
        preview_max_width=640,
        clip_enabled_default=False,
    )
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.set_settings({"clip_enabled": False, "burst_frames": 1})
    camera = db.create_camera(
        name="Garten",
        rtsp_url="rtsp://user:pass@192.168.1.50:554/stream1",
        motion_sensitivity=0.0015,
        cooldown_seconds=30,
    )
    manager = _FakeManager(db, settings.media_dir, settings, ai_enabled=True)
    worker = CameraWorker(manager, camera)

    black = np.zeros((120, 160, 3), dtype=np.uint8)
    bright = black.copy()
    bright[30:90, 30:90] = 255  # 18,75 % geändert

    worker._process_frame(black)
    assert db.list_events()[1] == 0
    worker._process_frame(bright)
    items, total = db.list_events()
    assert total == 1
    event = items[0]
    assert event["camera_name"] == "Garten"
    assert event["ai_status"] == "pending"
    assert event["motion_score"] > 0.01
    snapshot = settings.media_dir / event["snapshot"]
    assert snapshot.exists() and snapshot.stat().st_size > 0

    # Cooldown verhindert sofortiges Folgeereignis
    darker = bright.copy()
    darker[:] = 0
    worker._process_frame(darker)
    assert db.list_events()[1] == 1
    assert worker.latest_jpeg() is not None


def test_camera_worker_without_ai_sets_disabled(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        media_dir=tmp_path / "media",
        static_dir=tmp_path / "static",
        workers=False,
        ai_enabled=False,
        motion_check_interval=1,
        preview_max_width=640,
        clip_enabled_default=False,
    )
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.set_settings({"clip_enabled": False})
    camera = db.create_camera(
        name="Hof",
        rtsp_url="rtsp://user:pass@192.168.1.51:554/stream1",
    )
    manager = _FakeManager(db, settings.media_dir, settings, ai_enabled=False)
    worker = CameraWorker(manager, camera)
    worker._process_frame(np.zeros((120, 160, 3), dtype=np.uint8))
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    frame[10:100, 10:100] = 255
    worker._process_frame(frame)
    items, total = db.list_events()
    assert total == 1
    assert items[0]["ai_status"] == "disabled"


def test_ai_and_retention_worker_stop_join(tmp_path):
    """Regression: threading.Thread._stop darf nicht durch ein Event ersetzt werden."""
    db = Database(tmp_path / "db.sqlite3")
    media = tmp_path / "media"
    media.mkdir()
    service = AIService(enabled=True, backend="mock")
    service.start_loading()
    assert service.wait_until_ready(2.0)
    ai_worker = AIWorker(db, service, media, poll_interval=0.05)
    ai_worker.start()
    ai_worker.stop()
    ai_worker.join(timeout=2)
    assert not ai_worker.is_alive()

    from app.ai import RetentionWorker

    worker = RetentionWorker(db, media, interval=60)
    worker.start()
    worker.stop()
    worker.join(timeout=2)
    assert not worker.is_alive()


def test_camera_worker_stop_event_does_not_shadow_thread_stop(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "db.sqlite3",
        media_dir=tmp_path / "media",
        static_dir=tmp_path / "static",
        workers=False,
        ai_enabled=False,
    )
    db = Database(settings.db_path)
    camera = db.create_camera(name="Test", rtsp_url="rtsp://x/y")
    manager = _FakeManager(db, settings.media_dir, settings, ai_enabled=False)
    worker = CameraWorker(manager, camera)
    assert callable(worker._stop)  # Thread._stop ist nicht überschattet
    worker.stop()
    assert worker._stop_event.is_set()
