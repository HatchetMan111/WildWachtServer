import base64
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.ai import AIWorker, AIService, RetentionWorker, cleanup_by_quota
from app.camera import CameraWorker
from app.config import Settings
from app.db import Database
from app.main import create_app
from app.motion import is_night_frame, motion_bbox, motion_score
from app.notify import (
    MqttPublisher,
    NotificationService,
    NotificationWorker,
    build_state,
    discovery_messages,
    mqtt_topics,
    send_ntfy,
    send_webhook,
    should_notify,
)


class _FakeManager:
    def __init__(self, db, media_dir, settings, ai_enabled=True):
        self.db = db
        self.media_dir = media_dir
        self.settings = settings
        self.ai_enabled = ai_enabled


def _make_jpeg(path, image=None):
    import cv2

    if image is None:
        image = np.zeros((120, 160, 3), dtype=np.uint8)
        image[:] = (30, 120, 60)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded.tobytes())


def _camera_settings(tmp_path, **extra):
    return Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "wildwacht.sqlite3",
        media_dir=tmp_path / "data" / "media",
        static_dir=tmp_path / "static",
        workers=False,
        ai_enabled=True,
        audio_enabled=False if False else None,
        clip_enabled_default=False,
        motion_check_interval=1,
        preview_max_width=640,
        **extra,
    ) if False else Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "wildwacht.sqlite3",
        media_dir=tmp_path / "data" / "media",
        static_dir=tmp_path / "static",
        workers=False,
        ai_enabled=True,
        clip_enabled_default=False,
        motion_check_interval=1,
        preview_max_width=640,
        **extra,
    )


def _setup_worker(tmp_path, **db_settings):
    settings = _camera_settings(tmp_path)
    settings.ensure_dirs()
    db = Database(settings.db_path)
    base_settings = {
        "clip_enabled": False,
        "burst_frames": 1,
        "clip_preroll_seconds": 0,
    }
    base_settings.update(db_settings)
    db.set_settings(base_settings)
    manager = _FakeManager(db, settings.media_dir, settings, ai_enabled=True)
    return settings, db, manager


# ── Bewegungszonen & Tag/Nacht ──────────────────────────────────────────────
def test_motion_zones_only_count_changed_pixels_inside_zone():
    prev = np.zeros((120, 160), dtype=np.uint8)
    cur = prev.copy()
    cur[:, :80] = 255  # linke Hälfte geändert
    zone_right = [{"x": 0.5, "y": 0.0, "w": 0.5, "h": 1.0}]
    zone_left = [{"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}]
    assert motion_score(prev, cur, zones=zone_right) == 0.0
    assert motion_score(prev, cur, zones=zone_left) == pytest.approx(1.0)
    # ohne Zonen zählt die ganze Fläche
    assert motion_score(prev, cur) == pytest.approx(0.5)


def test_motion_bbox_returns_normalized_area_and_respects_zones():
    prev = np.zeros((120, 160), dtype=np.uint8)
    cur = prev.copy()
    cur[30:60, 10:70] = 255
    bbox = motion_bbox(prev, cur)
    assert bbox is not None
    assert bbox["x"] == pytest.approx(10 / 160, abs=1e-3)
    assert bbox["y"] == pytest.approx(30 / 120, abs=1e-3)
    assert bbox["w"] == pytest.approx(60 / 160, abs=1e-3)
    assert bbox["h"] == pytest.approx(30 / 120, abs=1e-3)
    # Zone rechts: Änderung links liegt außerhalb -> keine Bounding-Box
    zone_right = [{"x": 0.5, "y": 0.0, "w": 0.5, "h": 1.0}]
    assert motion_bbox(prev, cur, zones=zone_right) is None
    # Keine Änderung -> None
    assert motion_bbox(prev, prev.copy()) is None


def test_is_night_frame_detects_dark_and_infrared_images():
    colorful = np.full((120, 160, 3), (40, 120, 200), dtype=np.uint8)  # BGR, farbig
    assert is_night_frame(colorful) is False
    dark = np.full((120, 160, 3), (5, 8, 10), dtype=np.uint8)
    assert is_night_frame(dark) is True
    ir_gray = np.full((120, 160, 3), 180, dtype=np.uint8)  # hell, aber farblos
    assert is_night_frame(ir_gray) is True
    assert is_night_frame(np.full((120, 160), 10, dtype=np.uint8)) is True


def test_camera_respects_motion_zones(tmp_path):
    settings, db, manager = _setup_worker(tmp_path)
    camera = db.create_camera(
        name="Zone",
        rtsp_url="rtsp://x/y",
        motion_sensitivity=0.001,
        motion_zones=[{"x": 0.6, "y": 0.0, "w": 0.4, "h": 1.0}],
    )
    worker = CameraWorker(manager, camera)
    black = np.zeros((120, 160, 3), dtype=np.uint8)
    outside = black.copy()
    outside[:, :80] = 255  # nur außerhalb der Zone (Gauß-Blur-Rand fern)
    worker._process_frame(black, now=1.0)
    worker._process_frame(outside, now=1.1)
    assert db.list_events()[1] == 0
    inside = outside.copy()
    inside[:, 105:150] = 255
    worker._process_frame(inside, now=1.2)
    items, total = db.list_events()
    assert total == 1
    assert items[0]["motion_score"] > 0.002
    bbox = items[0]["motion_bbox"]
    assert bbox is not None
    assert bbox["x"] >= 0.6  # Bounding-Box bleibt innerhalb der Zone
    assert bbox["w"] > 0 and bbox["h"] > 0


def test_camera_uses_night_profile_for_sensitivity(tmp_path):
    settings, db, manager = _setup_worker(tmp_path)
    camera = db.create_camera(
        name="Nacht",
        rtsp_url="rtsp://x/y",
        motion_sensitivity=0.9,  # tagsüber extrem unempfindlich
        night_sensitivity=0.001,
        cooldown_seconds=20,
        night_cooldown_seconds=2,
    )
    worker = CameraWorker(manager, camera)
    day = np.full((120, 160, 3), (40, 120, 200), dtype=np.uint8)
    worker._process_frame(day, now=1.0)
    assert worker._is_night is False
    # kleines Ereignis im Tagmodus unter Schwelle 0.9
    day_moved = day.copy()
    day_moved[30:60, 30:60] = 0
    worker._process_frame(day_moved, now=1.1)
    assert db.list_events()[1] == 0
    # Nachtbild (IR, farblos): Empfindlichkeit 0.001 greift
    night = np.full((120, 160, 3), 120, dtype=np.uint8)
    worker._prev_small = None
    worker._process_frame(night, now=2.0)
    assert worker._is_night is True
    night_moved = night.copy()
    night_moved[20:50, 20:50] = 20
    worker._process_frame(night_moved, now=2.1)
    items, total = db.list_events()
    assert total == 1
    assert items[0]["started_at"]


# ── Burst, Best-Frame, Pre-Roll, Quota, Blank-Löschung ─────────────────────
def test_camera_burst_captures_frames_and_finalizes_event(tmp_path):
    settings, db, manager = _setup_worker(
        tmp_path, burst_frames=3, burst_interval_ms=100
    )
    camera = db.create_camera(name="Burst", rtsp_url="rtsp://x/y")
    worker = CameraWorker(manager, camera)
    black = np.zeros((120, 160, 3), dtype=np.uint8)
    bright = black.copy()
    bright[30:90, 30:90] = 255
    worker._process_frame(black, now=1.0)
    worker._process_frame(bright, now=1.1)
    items, total = db.list_events()
    assert total == 1
    event = items[0]
    assert event["ai_status"] == "capturing"
    assert len(event["frames"]) == 1
    worker._process_frame(bright, now=1.25)
    worker._process_frame(bright, now=1.45)
    event = db.get_event(event["id"])
    assert event["ai_status"] == "pending"
    assert len(event["frames"]) == 3
    for rel in event["frames"]:
        assert (settings.media_dir / rel).exists()
    assert event["snapshot"] == event["frames"][0]


def test_ai_worker_classifies_all_frames_and_picks_best(tmp_path):
    settings = _camera_settings(tmp_path)
    settings.ensure_dirs()
    db = Database(settings.db_path)
    media = settings.media_dir
    files = []
    for name in ("a", "b", "c"):
        rel = f"events/1/{name}.jpg"
        _make_jpeg(media / rel)
        files.append(rel)
    event = db.create_event(
        camera_id=1,
        camera_name="Burst",
        started_at="2026-12-18T10:00:00Z",
        snapshot=files[0],
        frames=files,
        motion_score=0.05,
        ai_status="pending",
    )

    class _FakeBackend:
        name = "mock"

        def __init__(self):
            self.seen = []

        def load(self):
            return None

        def predict(self, image_path, country=None):
            self.seen.append(Path(image_path).name)
            if image_path.endswith("b.jpg"):
                return {
                    "category": "animal",
                    "species_en": "european roe deer",
                    "species_de": "Reh",
                    "scientific_name": "Capreolus capreolus",
                    "confidence": 0.8,
                    "alternatives": [],
                }
            return {
                "category": "blank",
                "species_en": "",
                "species_de": "Leer",
                "scientific_name": "",
                "confidence": 0.95,
                "alternatives": [],
            }

    service = AIService(enabled=True, backend="mock")
    service._backend = _FakeBackend()
    service._state = "ready"
    worker = AIWorker(db, service, media)
    assert worker.process_once() is True
    updated = db.get_event(event["id"])
    assert len(service._backend.seen) == 3
    assert updated["ai_status"] == "analyzed"
    assert updated["species_de"] == "Reh"
    assert updated["snapshot"] == files[1]  # Tier-Frame statt Leer-Frame
    assert updated["frames"] == files


def test_clip_preroll_writes_buffered_frames(tmp_path, monkeypatch):
    settings, db, manager = _setup_worker(
        tmp_path, clip_enabled=True, clip_seconds=2, clip_preroll_seconds=1
    )
    import app.camera as camera_module

    class _FakeProc:
        def __init__(self):
            self.stdin = BytesIO()
            self.returncode = 0

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

    procs = []

    def fake_popen(cmd, **kwargs):
        proc = _FakeProc()
        Path(cmd[-1]).write_bytes(b"mp4")
        procs.append(proc)
        return proc

    monkeypatch.setattr(camera_module.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(camera_module.subprocess, "Popen", fake_popen)
    camera = db.create_camera(name="Clip", rtsp_url="rtsp://x/y")
    worker = CameraWorker(manager, camera)
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    # 1 Sekunde Pre-Roll bei 5 fps -> 5 Frames im Puffer
    for i in range(6):
        worker._process_frame(frame, now=1.0 + i * 0.2)
    moved = frame.copy()
    moved[20:80, 20:80] = 255
    worker._process_frame(moved, now=2.2)  # löst Ereignis + Clip aus
    items, total = db.list_events()
    assert total == 1
    proc = procs[0]
    # 120*160*3 Bytes pro Frame, mindestens Pre-Roll + aktuelles Bild
    assert len(proc.stdin.getvalue()) >= 6 * 120 * 160 * 3
    worker._finish_clip()
    event = db.get_event(items[0]["id"])
    assert event["clip"].endswith(".mp4")
    assert event["ended_at"]


def test_drop_blank_events_purges_only_old_blanks(tmp_path):
    settings = _camera_settings(tmp_path)
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.set_settings({"drop_blank_events": True, "clip_enabled": False})
    media = settings.media_dir
    old_rel = "events/1/old.jpg"
    new_rel = "events/1/new.jpg"
    _make_jpeg(media / old_rel)
    _make_jpeg(media / new_rel)
    old_time = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_event = db.create_event(
        camera_id=1, camera_name="X", started_at=old_time, snapshot=old_rel,
        motion_score=0.1, ai_status="analyzed", category="blank", species_de="Leer",
    )
    new_event = db.create_event(
        camera_id=1, camera_name="X", started_at=new_time, snapshot=new_rel,
        motion_score=0.1, ai_status="analyzed", category="blank", species_de="Leer",
    )
    animal = db.create_event(
        camera_id=1, camera_name="X", started_at=old_time, snapshot=old_rel,
        motion_score=0.1, ai_status="analyzed", category="animal", species_de="Reh",
    )
    service = AIService(enabled=True, backend="mock")
    worker = AIWorker(db, service, media)
    assert worker.purge_old_blanks() == 1
    assert db.get_event(old_event["id"]) is None
    assert not (media / old_rel).exists()
    assert db.get_event(new_event["id"]) is not None
    assert db.get_event(animal["id"]) is not None


def test_cleanup_by_quota_removes_oldest_events(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    media = tmp_path / "media"
    media.mkdir()
    big = b"x" * (400 * 1024)
    oldest = db.create_event(
        camera_id=1, camera_name="X", started_at="2026-12-15T10:00:00Z",
        snapshot="events/1/a.jpg", motion_score=0.1, ai_status="analyzed", category="animal",
    )
    middle = db.create_event(
        camera_id=1, camera_name="X", started_at="2026-12-16T10:00:00Z",
        snapshot="events/1/b.jpg", motion_score=0.1, ai_status="analyzed", category="animal",
    )
    newest = db.create_event(
        camera_id=1, camera_name="X", started_at="2026-12-17T10:00:00Z",
        snapshot="events/1/c.jpg", motion_score=0.1, ai_status="analyzed", category="animal",
    )
    for rel in ("events/1/a.jpg", "events/1/b.jpg", "events/1/c.jpg"):
        (media / rel).parent.mkdir(parents=True, exist_ok=True)
        (media / rel).write_bytes(big)
    removed = cleanup_by_quota(db, media, 1)  # 1,2 MB > 1 MB
    assert removed == 1
    assert db.get_event(oldest["id"]) is None
    assert not (media / "events/1/a.jpg").exists()
    assert db.get_event(middle["id"]) is not None
    assert db.get_event(newest["id"]) is not None


# ── Benachrichtigungen ──────────────────────────────────────────────────────
class _FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status


class _FakeOpener:
    def __init__(self, status=200):
        self.requests = []
        self.status = status

    def __call__(self, request, timeout=10):
        body = request.data.decode("utf-8") if getattr(request, "data", None) else ""
        headers = {k.lower(): v for k, v in dict(request.header_items()).items()}
        self.requests.append(
            {
                "url": request.full_url,
                "body": body,
                "headers": headers,
                "method": request.get_method(),
            }
        )
        class _Resp:
            status = self.status

            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *args):
                return False

            def getcode(self_inner):
                return self.status

        return _Resp()


class _FakePaho:
    def __init__(self, settings):
        self.settings = settings
        self.calls = []
        self.connected = False

    def will_set(self, topic, payload, retain=False):
        self.calls.append(("will", topic, payload, retain))

    def connect(self, host, port, keepalive=60):
        self.connected = True
        self.calls.append(("connect", host, port))

    def loop_start(self):
        self.calls.append(("loop_start",))

    def loop_stop(self):
        self.calls.append(("loop_stop",))

    def disconnect(self):
        self.connected = False
        self.calls.append(("disconnect",))

    def is_connected(self):
        return self.connected

    def publish(self, topic, payload, retain=False):
        self.calls.append(("publish", topic, payload, retain))
        return SimpleNamespace(rc=0)


def _analyzed_event(db, **kwargs):
    base = dict(
        camera_id=1,
        camera_name="Garten",
        started_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        snapshot="events/1/x.jpg",
        motion_score=0.05,
        ai_status="analyzed",
        category="animal",
        species_de="Reh",
        species_en="european roe deer",
        scientific_name="Capreolus capreolus",
        confidence=0.8,
    )
    base.update(kwargs)
    return db.create_event(**base)


def test_notify_filter_categories_confidence_species():
    settings = {
        "notify_categories": "animal",
        "notify_min_confidence": 0.5,
        "notify_species": "Reh, Fuchs",
    }
    assert should_notify(
        {"category": "animal", "confidence": 0.8, "species_de": "Reh"}, settings
    ) is True
    assert should_notify(
        {"category": "animal", "confidence": 0.8, "species_de": "Rotfuchs"}, settings
    ) is True
    assert should_notify(
        {"category": "animal", "confidence": 0.4, "species_de": "Reh"}, settings
    ) is False
    assert should_notify(
        {"category": "person", "confidence": 0.9, "species_de": "Mensch"}, settings
    ) is False
    assert should_notify(
        {"category": "animal", "confidence": 0.9, "species_de": "Dachs"}, settings
    ) is False
    assert should_notify(
        {"category": "animal", "confidence": 0.9, "species_de": "Reh"},
        {**settings, "notify_species": ""},
    ) is True


def test_notification_service_sends_ntfy_and_webhook(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    event = _analyzed_event(db)
    db.set_settings(
        {
            "notify_enabled": True,
            "notify_ntfy_server": "https://ntfy.example",
            "notify_ntfy_topic": "wildwacht-test",
            "notify_ntfy_token": "tok123",
            "notify_webhook_url": "https://hook.example/notify",
            "notify_webhook_secret": "geheim",
            "notify_categories": "animal",
            "notify_min_confidence": 0.5,
            "notify_public_url": "http://10.0.0.5:8786",
        }
    )
    opener = _FakeOpener()
    service = NotificationService(db, mqtt_publisher=MqttPublisher(client_factory=_FakePaho), opener=opener)
    assert service.process_pending() == 1
    assert len(opener.requests) == 2
    ntfy_req = next(r for r in opener.requests if r["url"] == "https://ntfy.example")
    assert ntfy_req["headers"]["authorization"] == "Bearer tok123"
    ntfy_body = json.loads(ntfy_req["body"])
    assert ntfy_body["topic"] == "wildwacht-test"
    assert "Reh" in ntfy_body["title"]
    assert "Reh" in ntfy_body["message"]
    hook_req = next(r for r in opener.requests if r["url"] == "https://hook.example/notify")
    hook_body = json.loads(hook_req["body"])
    assert hook_body["event"]["species_de"] == "Reh"
    assert hook_body["event"]["snapshot_url"].startswith("http://10.0.0.5:8786/")
    assert hook_req["headers"]["x-wildwacht-secret"] == "geheim"
    updated = db.get_event(event["id"])
    assert updated["notified"] is True
    assert "ntfy:ok" in updated["notify_info"]
    assert "webhook:ok" in updated["notify_info"]
    # zweiter Durchlauf sendet nicht erneut
    assert service.process_pending() == 0
    assert len(opener.requests) == 2


def test_notification_service_marks_filtered_events_without_sending(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    event = _analyzed_event(db, category="person", species_de="Mensch", confidence=0.99)
    db.set_settings({"notify_enabled": True, "notify_webhook_url": "https://hook.example/x"})
    opener = _FakeOpener()
    service = NotificationService(db, mqtt_publisher=MqttPublisher(client_factory=_FakePaho), opener=opener)
    assert service.process_pending() == 1
    assert opener.requests == []
    stored = db.get_event(event["id"])
    assert stored["notified"] is True
    assert stored["notify_info"] == "gefiltert"


def test_mqtt_home_assistant_discovery_and_event_publish(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    event = _analyzed_event(db)
    settings = {
        **db.get_settings(),
        "notify_mqtt_enabled": True,
        "notify_mqtt_host": "mqtt.example",
        "notify_mqtt_port": 1883,
        "notify_mqtt_prefix": "wildwacht",
        "notify_mqtt_discovery_prefix": "homeassistant",
        "notify_mqtt_discovery": True,
        "notify_categories": "animal",
    }
    db.set_settings(settings)
    publisher = MqttPublisher(client_factory=_FakePaho)
    service = NotificationService(db, mqtt_publisher=publisher)
    assert service.process_pending() == 1
    client = publisher._client
    assert client is not None and client.connected
    topics = mqtt_topics(db.get_settings())
    publishes = [call for call in client.calls if call[0] == "publish"]
    topic_set = {call[1] for call in publishes}
    assert topics["availability"] in topic_set
    assert topics["state"] in topic_set
    assert topics["event"] in topic_set
    assert "homeassistant/sensor/wildwacht/last_species/config" in topic_set
    assert "homeassistant/sensor/wildwacht/events_today/config" in topic_set
    disc = next(call for call in publishes if call[1].endswith("last_species/config"))
    assert disc[3] is True  # retained
    payload = json.loads(disc[2])
    assert payload["unique_id"] == "wildwacht_last_species"
    assert payload["device"]["identifiers"] == ["wildwacht"]
    event_msg = next(call for call in publishes if call[1] == topics["event"])
    event_data = json.loads(event_msg[2])
    assert event_data["species_de"] == "Reh"
    state_msg = [call for call in publishes if call[1] == topics["state"]][-1]
    state_data = json.loads(state_msg[2])
    assert state_data["last_species"] == "Reh"
    assert state_data["events_total"] == 1
    status = service.status()
    assert status["mqtt"] is True and status["mqtt_connected"] is True


def test_mqtt_configure_waits_for_connack(tmp_path):
    class _SlowConnackPaho(_FakePaho):
        def __init__(self, settings):
            super().__init__(settings)
            self.polls = 0

        def is_connected(self):
            self.polls += 1
            return self.connected and self.polls >= 3

    publisher = MqttPublisher(client_factory=_SlowConnackPaho)
    db = Database(tmp_path / "db.sqlite3")
    settings = {
        **db.get_settings(),
        "notify_mqtt_enabled": True,
        "notify_mqtt_host": "mqtt.example",
        "notify_mqtt_port": 1883,
    }
    assert publisher.configure(settings) is True
    assert publisher._client is not None
    assert publisher._client.polls >= 3
    assert publisher.is_connected() is True


def test_notification_worker_stop_join(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    service = NotificationService(db, mqtt_publisher=MqttPublisher(client_factory=_FakePaho))
    worker = NotificationWorker(service, poll_interval=0.05)
    worker.start()
    worker.stop()
    worker.join(timeout=2)
    assert not worker.is_alive()


# ── API: Einstellungen, Zonen, Korrektur, Arten, Frames, Auth, PWA ─────────
@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "wildwacht.sqlite3",
        media_dir=tmp_path / "data" / "media",
        static_dir=tmp_path / "static",
        workers=False,
        ai_enabled=True,
        ai_backend="mock",
        country="DEU",
        clip_enabled_default=False,
    )


@pytest.fixture
def client(settings):
    app = create_app(settings, start_workers=False)
    with TestClient(app) as test_client:
        yield test_client


def test_settings_new_fields_update_and_validation(client):
    response = client.put(
        "/api/settings",
        json={
            "burst_frames": 2,
            "burst_interval_ms": 500,
            "clip_preroll_seconds": 3,
            "drop_blank_events": True,
            "storage_quota_mb": 512,
            "notify_enabled": True,
            "notify_ntfy_topic": "mein-thema",
            "notify_categories": "animal,person",
            "notify_min_confidence": 0.4,
            "notify_public_url": "http://10.0.0.5:8786/",
        },
    )
    assert response.status_code == 200, response.text
    updated = response.json()["settings"]
    assert updated["burst_frames"] == 2
    assert updated["drop_blank_events"] is True
    assert updated["storage_quota_mb"] == 512
    assert updated["notify_categories"] == "animal,person"
    assert updated["notify_min_confidence"] == pytest.approx(0.4)
    assert updated["notify_public_url"] == "http://10.0.0.5:8786"
    assert client.put("/api/settings", json={"notify_categories": "alien"}).status_code == 422
    assert client.put("/api/settings", json={"notify_webhook_url": "ftp://x"}).status_code == 422
    assert client.put("/api/settings", json={"burst_frames": 9}).status_code == 422


def test_camera_zones_and_night_profile_api(client):
    response = client.post(
        "/api/cameras",
        json={
            "name": "Garten",
            "rtsp_url": "rtsp://user:pass@192.168.1.50:554/stream1",
            "night_sensitivity": 0.004,
            "night_cooldown_seconds": 30,
            "motion_zones": [{"x": 0.1, "y": 0.4, "w": 0.5, "h": 0.4}],
        },
    )
    assert response.status_code == 201, response.text
    cam = response.json()
    assert cam["night_sensitivity"] == pytest.approx(0.004)
    assert cam["night_cooldown_seconds"] == 30
    assert cam["motion_zones"] == [{"x": 0.1, "y": 0.4, "w": 0.5, "h": 0.4}]
    response = client.patch("/api/cameras/1", json={"motion_zones": [{"x": 0, "y": 0, "w": 0.2, "h": 0.2}]})
    assert response.status_code == 200
    assert response.json()["motion_zones"][0]["w"] == 0.2
    assert client.patch("/api/cameras/1", json={"motion_zones": [{"x": 0, "y": 0, "w": 0, "h": 0.2}]}).status_code == 422


def test_manual_species_correction_and_species_detail(client, settings):
    db = client.app.state.db
    media = settings.media_dir
    rel1 = "events/1/a.jpg"
    rel2 = "events/1/b.jpg"
    _make_jpeg(media / rel1)
    _make_jpeg(media / rel2)
    event = db.create_event(
        camera_id=1, camera_name="Garten", started_at="2026-12-18T10:00:00Z",
        snapshot=rel1, frames=[rel1, rel2], motion_score=0.05, ai_status="analyzed",
        category="animal", species_de="Reh", species_en="european roe deer",
        scientific_name="Capreolus capreolus", confidence=0.6,
    )
    response = client.patch(
        f"/api/events/{event['id']}",
        json={
            "species_de": "Dachs",
            "species_en": "eurasian badger",
            "scientific_name": "Meles meles",
            "category": "animal",
            "reviewed": True,
        },
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["species_de"] == "Dachs"
    assert updated["manual_override"] is True
    assert updated["frame_urls"] == [
        f"/api/events/{event['id']}/frame/0.jpg",
        f"/api/events/{event['id']}/frame/1.jpg",
    ]
    assert client.get(f"/api/events/{event['id']}/frame/1.jpg").status_code == 200
    assert client.get(f"/api/events/{event['id']}/frame/9.jpg").status_code == 404

    detail = client.get("/api/species/detail", params={"name": "Dachs"})
    assert detail.status_code == 200
    detail_data = detail.json()
    assert detail_data["count"] == 1
    assert detail_data["best_event"]["species_de"] == "Dachs"
    assert detail_data["events"][0]["snapshot_url"].endswith("snapshot.jpg")
    assert client.get("/api/species/detail", params={"name": "Nope"}).status_code == 404

    options = client.get("/api/species/options").json()["items"]
    names = {item["species_de"] for item in options}
    assert {"Reh", "Dachs", "Mensch", "Leer"} <= names


def test_notify_test_endpoint_uses_override_settings(client, monkeypatch):
    import app.notify as notify_module

    opener = _FakeOpener()
    client.app.state.notifier._opener = opener
    response = client.post(
        "/api/notify/test",
        json={
            "notify_ntfy_server": "https://ntfy.example",
            "notify_ntfy_topic": "test",
            "notify_webhook_url": "https://hook.example/x",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    channels = {r["channel"]: r for r in data["results"]}
    assert channels["ntfy"]["ok"] is True
    assert channels["webhook"]["ok"] is True
    assert len(opener.requests) == 2


def test_manual_notify_endpoint_bypasses_filter_and_reports_status(client, settings):
    db = client.app.state.db
    rel = "events/1/m.jpg"
    _make_jpeg(settings.media_dir / rel)
    event = db.create_event(
        camera_id=1,
        camera_name="Garten",
        started_at="2026-12-18T10:00:00Z",
        snapshot=rel,
        motion_score=0.02,
        motion_bbox={"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4},
        ai_status="analyzed",
        category="person",
        species_de="Mensch",
        species_en="human",
        confidence=0.95,
    )
    assert event["motion_bbox"] == {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}
    client.put(
        "/api/settings",
        json={
            "notify_enabled": True,
            "notify_webhook_url": "https://hook.example/x",
            "notify_categories": "animal",
        },
    )
    opener = _FakeOpener()
    client.app.state.notifier._opener = opener
    assert client.app.state.notifier.process_pending() == 1
    assert opener.requests == []
    filtered = client.get(f"/api/events/{event['id']}").json()
    assert filtered["notified"] is True
    assert filtered["notify_info"] == "gefiltert"
    assert filtered["motion_bbox"] == {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}

    response = client.post(f"/api/events/{event['id']}/notify")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True
    assert data["results"] == ["webhook:ok"]
    assert data["event"]["notify_info"] == "webhook:ok"
    assert len(opener.requests) == 1

    client.put("/api/settings", json={"notify_enabled": False})
    response = client.post(f"/api/events/{event['id']}/notify")
    assert response.status_code == 400
    assert client.post("/api/events/99999/notify").status_code == 404


def test_optional_basic_auth(settings):
    secured = replace(settings, auth_user="admin", auth_password="geheim")
    app = create_app(secured, start_workers=False)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/api/overview")
        assert response.status_code == 401
        assert "Basic" in response.headers.get("www-authenticate", "")
        token = base64.b64encode(b"admin:geheim").decode()
        response = client.get("/api/overview", headers={"Authorization": f"Basic {token}"})
        assert response.status_code == 200
        assert response.json()["auth_enabled"] is True
        wrong = base64.b64encode(b"admin:falsch").decode()
        assert client.get("/api/overview", headers={"Authorization": f"Basic {wrong}"}).status_code == 401


def test_pwa_static_routes(client, settings):
    static_dir = settings.static_dir
    (static_dir / "icons").mkdir(parents=True, exist_ok=True)
    (static_dir / "manifest.webmanifest").write_text('{"name":"WildWacht"}', encoding="utf-8")
    (static_dir / "sw.js").write_text("self.addEventListener('fetch', () => {});", encoding="utf-8")
    (static_dir / "icons" / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert client.get("/sw.js").status_code == 200
    assert client.get("/icons/icon-192.png").status_code == 200
    assert client.get("/icons/unbekannt.png").status_code == 404


def test_database_migrates_old_schema(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE cameras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            rtsp_url TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            motion_sensitivity REAL NOT NULL DEFAULT 0.0015,
            cooldown_seconds INTEGER NOT NULL DEFAULT 20,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL,
            camera_name TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            ended_at TEXT,
            snapshot TEXT NOT NULL DEFAULT '',
            clip TEXT NOT NULL DEFAULT '',
            motion_score REAL NOT NULL DEFAULT 0,
            category TEXT NOT NULL DEFAULT 'unknown',
            species_en TEXT NOT NULL DEFAULT '',
            species_de TEXT NOT NULL DEFAULT '',
            scientific_name TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 0,
            alternatives TEXT NOT NULL DEFAULT '[]',
            ai_status TEXT NOT NULL DEFAULT 'pending',
            ai_error TEXT NOT NULL DEFAULT '',
            reviewed INTEGER NOT NULL DEFAULT 0,
            false_positive INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO events (camera_id, camera_name, started_at, snapshot, category, species_de, ai_status, created_at)
        VALUES (1, 'Alt', '2026-12-01T10:00:00Z', 'old.jpg', 'animal', 'Reh', 'analyzed', '2026-12-01T10:00:00Z');
        """
    )
    conn.commit()
    conn.close()
    db = Database(path)
    camera = db.create_camera(name="Neu", rtsp_url="rtsp://x/y")
    assert camera["motion_zones"] == []
    assert camera["night_sensitivity"] is None
    old = db.get_event(1)
    assert old["frames"] == ["old.jpg"]
    assert old["notified"] is True  # alte Ereignisse nicht nachträglich senden
    assert old["manual_override"] is False
