import json
from datetime import datetime, timezone

import pytest


def _create_camera(client, name="Garten", **extra):
    payload = {
        "name": name,
        "location": "Hof",
        "rtsp_url": "rtsp://user:pass@192.168.1.50:554/stream1",
        **extra,
    }
    response = client.post("/api/cameras", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _create_event(app, *, camera_id=1, camera_name="Garten", started_at=None, snapshot_rel=None, **kwargs):
    db = app.state.db
    media = app.state.settings.media_dir
    if started_at is None:
        started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if snapshot_rel is None:
        snapshot_rel = f"events/{camera_id}/event-{kwargs.get('species_de', 'test')}.jpg"
    snapshot_path = media / snapshot_rel
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_bytes(b"\xff\xd8\xff\xd9")
    reviewed = kwargs.pop("reviewed", None)
    false_positive = kwargs.pop("false_positive", None)
    event = db.create_event(
        camera_id=camera_id,
        camera_name=camera_name,
        started_at=started_at,
        snapshot=snapshot_rel,
        motion_score=kwargs.pop("motion_score", 0.02),
        **kwargs,
    )
    updates = {}
    if reviewed is not None:
        updates["reviewed"] = reviewed
    if false_positive is not None:
        updates["false_positive"] = false_positive
    if updates:
        event = db.update_event_review(event["id"], updates)
    return event


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["app"] == "WildWacht"
    assert data["version"] == "1.2.0"


def test_camera_crud_and_validation(client):
    camera = _create_camera(client)
    assert camera["id"] == 1
    assert camera["enabled"] is True
    assert camera["status"]["state"] in {"inactive", "offline"}

    response = client.post(
        "/api/cameras",
        json={"name": "Kaputt", "rtsp_url": "ftp://nope"},
    )
    assert response.status_code == 422

    response = client.post("/api/cameras", json={"name": "  ", "rtsp_url": "rtsp://x/y"})
    assert response.status_code == 422

    response = client.get("/api/cameras")
    assert response.status_code == 200
    assert len(response.json()["items"]) == 1

    response = client.patch(
        "/api/cameras/1",
        json={"name": "Gartentor", "motion_sensitivity": 0.004, "cooldown_seconds": 45},
    )
    assert response.status_code == 200
    updated = response.json()
    assert updated["name"] == "Gartentor"
    assert updated["motion_sensitivity"] == pytest.approx(0.004)
    assert updated["cooldown_seconds"] == 45

    response = client.patch("/api/cameras/999", json={"name": "X"})
    assert response.status_code == 404

    response = client.delete("/api/cameras/1")
    assert response.status_code == 200
    assert client.get("/api/cameras").json()["items"] == []
    assert client.delete("/api/cameras/1").status_code == 404


def test_settings_get_and_update(client):
    response = client.get("/api/settings")
    assert response.status_code == 200
    settings = response.json()["settings"]
    assert settings["country"] == "DEU"
    assert settings["retention_days"] == 30
    assert settings["clip_enabled"] is True

    response = client.put(
        "/api/settings",
        json={"retention_days": 14, "clip_enabled": False, "clip_seconds": 5, "country": "deu"},
    )
    assert response.status_code == 200
    updated = response.json()["settings"]
    assert updated["retention_days"] == 14
    assert updated["clip_enabled"] is False
    assert updated["clip_seconds"] == 5
    assert updated["country"] == "DEU"
    assert updated["burst_frames"] == 3

    assert client.put("/api/settings", json={"country": "DEUTSCHLAND"}).status_code == 422
    assert client.put("/api/settings", json={"retention_days": 0}).status_code == 422
    assert client.put("/api/settings", json={"clip_seconds": 99}).status_code == 422


def test_camera_test_endpoint(client, monkeypatch):
    camera = _create_camera(client)

    import app.main as main_module

    monkeypatch.setattr(
        main_module,
        "test_rtsp",
        lambda url, timeout: {"ok": True, "message": "Stream erreichbar", "width": 1280, "height": 720},
    )
    response = client.post("/api/cameras/test", json={"rtsp_url": camera["rtsp_url"]})
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["width"] == 1280

    response = client.post("/api/cameras/1/test")
    assert response.status_code == 200
    assert response.json()["ok"] is True

    response = client.post("/api/cameras/test", json={"rtsp_url": "kaputt"})
    assert response.status_code == 422


def test_camera_snapshot_endpoint(client, app, monkeypatch):
    camera = _create_camera(client)
    assert client.get("/api/cameras/1/snapshot.jpg").status_code == 404

    monkeypatch.setattr(app.state.cameras, "latest_jpeg", lambda camera_id: b"\xff\xd8JPEG")
    response = client.get("/api/cameras/1/snapshot.jpg")
    assert response.status_code == 200
    assert response.content == b"\xff\xd8JPEG"
    assert response.headers["content-type"] == "image/jpeg"


def test_event_list_filters_and_detail(client, app):
    _create_camera(client, "Garten")
    _create_camera(client, "Hof", rtsp_url="rtsp://user:pass@192.168.1.51:554/stream1")
    first = _create_event(
        app,
        camera_id=1,
        camera_name="Garten",
        started_at="2026-12-17T08:00:00Z",
        category="animal",
        species_en="red fox",
        species_de="Rotfuchs",
        scientific_name="Vulpes vulpes",
        confidence=0.91,
        ai_status="analyzed",
        alternatives=[{"species_en": "red fox", "species_de": "Rotfuchs", "confidence": 0.91}],
    )
    second = _create_event(
        app,
        camera_id=2,
        camera_name="Hof",
        started_at="2026-12-16T20:00:00Z",
        category="person",
        species_en="human",
        species_de="Mensch",
        confidence=0.99,
        ai_status="analyzed",
    )
    third = _create_event(
        app,
        camera_id=1,
        camera_name="Garten",
        started_at="2026-12-17T09:00:00Z",
        category="animal",
        species_en="european roe deer",
        species_de="Reh",
        confidence=0.88,
        ai_status="analyzed",
        reviewed=True,
    )

    response = client.get("/api/events")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 3
    assert [item["id"] for item in data["items"]] == [third["id"], first["id"], second["id"]]
    assert data["items"][0]["snapshot_url"] == f"/api/events/{third['id']}/snapshot.jpg"
    assert data["items"][0]["category_label"] == "Tier"

    response = client.get("/api/events", params={"camera_id": 1})
    assert response.json()["total"] == 2

    response = client.get("/api/events", params={"category": "person"})
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["id"] == second["id"]

    response = client.get("/api/events", params={"species": "Rotfuchs"})
    assert response.json()["total"] == 1

    response = client.get("/api/events", params={"reviewed": "false"})
    assert response.json()["total"] == 2

    response = client.get("/api/events", params={"q": "Hof"})
    assert response.json()["total"] == 1

    response = client.get("/api/events", params={"since": "2026-12-17T00:00:00Z"})
    assert response.json()["total"] == 2

    response = client.get("/api/events", params={"limit": 1, "offset": 1})
    assert response.json()["total"] == 3
    assert len(response.json()["items"]) == 1
    assert response.json()["items"][0]["id"] == first["id"]

    detail = client.get(f"/api/events/{first['id']}")
    assert detail.status_code == 200
    assert detail.json()["species_de"] == "Rotfuchs"
    assert detail.json()["alternatives"][0]["species_de"] == "Rotfuchs"
    assert client.get("/api/events/9999").status_code == 404


def test_event_review_actions_and_delete(client, app):
    _create_camera(client)
    event = _create_event(
        app,
        category="animal",
        species_en="red fox",
        species_de="Rotfuchs",
        confidence=0.9,
        ai_status="analyzed",
    )
    snapshot_path = app.state.settings.media_dir / event["snapshot"]
    assert snapshot_path.exists()

    response = client.patch(f"/api/events/{event['id']}", json={"reviewed": True})
    assert response.status_code == 200
    assert response.json()["reviewed"] is True

    response = client.patch(f"/api/events/{event['id']}", json={"false_positive": True})
    assert response.status_code == 200
    data = response.json()
    assert data["false_positive"] is True
    assert data["reviewed"] is True

    response = client.patch(f"/api/events/{event['id']}", json={"false_positive": False})
    assert response.json()["false_positive"] is False

    response = client.get(f"/api/events/{event['id']}/snapshot.jpg")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"

    response = client.delete(f"/api/events/{event['id']}")
    assert response.status_code == 200
    assert client.get(f"/api/events/{event['id']}").status_code == 404
    assert not snapshot_path.exists()
    assert client.delete(f"/api/events/{event['id']}").status_code == 404


def test_event_csv_export(client, app):
    _create_camera(client)
    _create_event(
        app,
        category="animal",
        species_en="red fox",
        species_de="Rotfuchs",
        scientific_name="Vulpes vulpes",
        confidence=0.91,
        ai_status="analyzed",
    )
    response = client.get("/api/events/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff")
    assert "ID;Zeit (UTC);Kamera" in text
    assert "Rotfuchs" in text
    assert "Vulpes vulpes" in text


def test_overview_and_species_statistics(client, app):
    _create_camera(client)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _create_event(app, started_at=now, category="animal", species_de="Reh", species_en="european roe deer", ai_status="analyzed", confidence=0.9)
    _create_event(app, started_at=now, category="animal", species_de="Reh", species_en="european roe deer", ai_status="analyzed", confidence=0.8)
    _create_event(app, started_at=now, category="animal", species_de="Rotfuchs", species_en="red fox", ai_status="analyzed", confidence=0.9)
    _create_event(app, started_at=now, category="person", species_de="Mensch", species_en="human", ai_status="analyzed", confidence=0.95)
    _create_event(app, started_at=now, category="animal", species_de="Dachs", species_en="eurasian badger", ai_status="analyzed", confidence=0.9, false_positive=True)

    response = client.get("/api/overview")
    assert response.status_code == 200
    data = response.json()
    assert data["cameras_total"] == 1
    assert data["events_today"] == 4
    assert data["events_total"] == 4
    assert data["species_today"] == 2
    assert data["unreviewed"] == 4
    assert len(data["daily"]) == 7
    assert data["daily"][-1]["count"] == 4
    assert data["top_species"][0]["species_de"] == "Reh"
    assert data["top_species"][0]["count"] == 2
    assert "Dachs" not in [item["species_de"] for item in data["top_species"]]
    assert len(data["recent_events"]) == 4

    response = client.get("/api/species")
    assert response.status_code == 200
    species = response.json()
    by_name = {item["species_de"]: item for item in species["items"]}
    assert by_name["Reh"]["count"] == 2
    assert by_name["Rotfuchs"]["count"] == 1
    assert "Dachs" not in by_name  # Fehlalarm zählt nicht
    assert species["species_total"] == 2
    assert species["events_total"] == 4


def test_system_and_ai_endpoints(client):
    response = client.get("/api/system")
    assert response.status_code == 200
    system = response.json()
    assert system["app"] == "WildWacht"
    assert system["version"] == "1.2.0"
    assert system["workers"] is False

    response = client.get("/api/ai/status")
    assert response.status_code == 200
    ai = response.json()
    assert ai["enabled"] is True
    assert ai["backend"] == "mock"
    assert ai["pending"] == 0

    response = client.post("/api/ai/retry")
    assert response.status_code == 200
    assert response.json()["state"] in {"idle", "loading", "ready"}


def test_frontend_fallback_and_static_serving(client, app, tmp_path):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["app"] == "WildWacht"

    response = client.get("/api/unbekannt")
    assert response.status_code == 404

    static_dir = app.state.settings.static_dir
    static_dir.mkdir(parents=True, exist_ok=True)
    (static_dir / "index.html").write_text("<!doctype html><title>WildWacht</title>", encoding="utf-8")
    response = client.get("/ereignisse")
    assert response.status_code == 200
    assert "WildWacht" in response.text
