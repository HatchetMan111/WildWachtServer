"""Benachrichtigungen: ntfy, Webhook und MQTT/Home-Assistant-Discovery."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote, urlparse

from .config import APP_NAME, APP_VERSION
from .db import Database, parse_iso
from .species import CATEGORY_LABELS

log = logging.getLogger("wildwacht.notify")


class NotificationError(RuntimeError):
    """Fehler beim Senden einer Benachrichtigung."""


def _category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category or "Ereignis")


def _local_time(iso_value: str) -> str:
    dt = parse_iso(iso_value or "")
    if dt is None:
        return iso_value or ""
    return dt.astimezone().strftime("%d.%m.%Y %H:%M")


def event_title(event: dict) -> str:
    species = (event.get("species_de") or event.get("species_en") or "").strip()
    if species:
        return f"WildWacht: {species}"
    return f"WildWacht: {_category_label(event.get('category') or '')}"


def event_message(event: dict, public_url: str = "") -> str:
    lines = []
    species = (event.get("species_de") or event.get("species_en") or "").strip()
    scientific = (event.get("scientific_name") or "").strip()
    if species:
        line = species
        if scientific:
            line += f" ({scientific})"
        lines.append(line)
    else:
        lines.append(_category_label(event.get("category") or ""))
    confidence = float(event.get("confidence") or 0)
    if confidence > 0:
        lines.append(f"Konfidenz: {round(confidence * 100)} %")
    if event.get("camera_name"):
        lines.append(f"Kamera: {event['camera_name']}")
    if event.get("started_at"):
        lines.append(f"Zeit: {_local_time(event['started_at'])}")
    if event.get("id"):
        lines.append(f"Ereignis #{event['id']}")
    base = (public_url or "").strip().rstrip("/")
    if base and event.get("id"):
        lines.append(f"Details: {base}/#events")
    return "\n".join(lines)


def event_payload(event: dict, public_url: str = "") -> dict:
    data = {
        "id": event.get("id"),
        "camera_id": event.get("camera_id"),
        "camera_name": event.get("camera_name") or "",
        "started_at": event.get("started_at") or "",
        "ended_at": event.get("ended_at"),
        "category": event.get("category") or "unknown",
        "category_label": _category_label(event.get("category") or ""),
        "species_de": event.get("species_de") or "",
        "species_en": event.get("species_en") or "",
        "scientific_name": event.get("scientific_name") or "",
        "confidence": float(event.get("confidence") or 0),
        "motion_score": float(event.get("motion_score") or 0),
        "ai_status": event.get("ai_status") or "",
        "snapshot_url": f"/api/events/{event.get('id')}/snapshot.jpg" if event.get("snapshot") else None,
        "clip_url": f"/api/events/{event.get('id')}/clip.mp4" if event.get("clip") else None,
    }
    base = (public_url or "").strip().rstrip("/")
    if base and event.get("id"):
        data["public_url"] = base
        if data["snapshot_url"]:
            data["snapshot_url"] = base + data["snapshot_url"]
        if data["clip_url"]:
            data["clip_url"] = base + data["clip_url"]
    return data


def should_notify(event: dict, settings: dict[str, Any]) -> bool:
    """Prüft Kategorie-, Arten- und Konfidenz-Filter für ein Ereignis."""
    categories = {
        part.strip().lower()
        for part in str(settings.get("notify_categories") or "animal").split(",")
        if part.strip()
    }
    category = str(event.get("category") or "unknown").lower()
    if category not in categories:
        return False
    min_confidence = float(settings.get("notify_min_confidence") or 0.0)
    if float(event.get("confidence") or 0.0) < min_confidence:
        return False
    species_filter = str(settings.get("notify_species") or "").strip()
    if species_filter:
        terms = [t.strip().lower() for t in species_filter.split(",") if t.strip()]
        haystack = " ".join(
            str(event.get(k) or "")
            for k in ("species_de", "species_en", "scientific_name")
        ).lower()
        if not any(term in haystack for term in terms):
            return False
    return True


def send_ntfy(
    settings: dict[str, Any],
    event: dict,
    *,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> str:
    topic = str(settings.get("notify_ntfy_topic") or "").strip().strip("/")
    if not topic:
        raise NotificationError("ntfy-Topic fehlt")
    server = str(settings.get("notify_ntfy_server") or "https://ntfy.sh").strip().rstrip("/")
    if not server.lower().startswith(("http://", "https://")):
        raise NotificationError("ntfy-Server muss mit http:// oder https:// beginnen")
    public_url = str(settings.get("notify_public_url") or "").strip()
    payload: dict[str, Any] = {
        "topic": topic,
        "title": event_title(event),
        "message": event_message(event, public_url),
        "priority": 3,
    }
    base = public_url.rstrip("/")
    if base and event.get("id"):
        payload["click"] = f"{base}/api/events/{event['id']}/snapshot.jpg"
    headers = {"Content-Type": "application/json", "User-Agent": f"{APP_NAME}/{APP_VERSION}"}
    token = str(settings.get("notify_ntfy_token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        server,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with opener(request, timeout=10) as response:
            status = getattr(response, "status", None) or response.getcode()
    except Exception as exc:  # noqa: BLE001
        raise NotificationError(f"ntfy nicht erreichbar: {exc}") from exc
    if status and not (200 <= int(status) < 300):
        raise NotificationError(f"ntfy antwortete mit HTTP {status}")
    return "ntfy:ok"


def send_webhook(
    settings: dict[str, Any],
    event: dict,
    *,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> str:
    url = str(settings.get("notify_webhook_url") or "").strip()
    if not url:
        raise NotificationError("Webhook-URL fehlt")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise NotificationError("Webhook-URL ist ungültig")
    public_url = str(settings.get("notify_public_url") or "").strip()
    payload = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "event": event_payload(event, public_url),
        "title": event_title(event),
        "message": event_message(event, public_url),
    }
    headers = {"Content-Type": "application/json", "User-Agent": f"{APP_NAME}/{APP_VERSION}"}
    secret = str(settings.get("notify_webhook_secret") or "").strip()
    if secret:
        headers["X-WildWacht-Secret"] = secret
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with opener(request, timeout=10) as response:
            status = getattr(response, "status", None) or response.getcode()
    except Exception as exc:  # noqa: BLE001
        raise NotificationError(f"Webhook nicht erreichbar: {exc}") from exc
    if status and not (200 <= int(status) < 300):
        raise NotificationError(f"Webhook antwortete mit HTTP {status}")
    return "webhook:ok"


# ── MQTT / Home Assistant ───────────────────────────────────────────────────
def mqtt_topics(settings: dict[str, Any]) -> dict[str, str]:
    prefix = str(settings.get("notify_mqtt_prefix") or "wildwacht").strip().strip("/")
    if not prefix:
        prefix = "wildwacht"
    return {
        "prefix": prefix,
        "availability": f"{prefix}/availability",
        "state": f"{prefix}/state",
        "event": f"{prefix}/event",
    }


def discovery_messages(settings: dict[str, Any]) -> list[tuple[str, str]]:
    """Liefert (Topic, JSON-Payload) für Home-Assistant-MQTT-Discovery."""
    if not settings.get("notify_mqtt_discovery", True):
        return []
    disc_prefix = (
        str(settings.get("notify_mqtt_discovery_prefix") or "homeassistant")
        .strip()
        .strip("/")
        or "homeassistant"
    )
    topics = mqtt_topics(settings)
    device = {
        "identifiers": ["wildwacht"],
        "name": APP_NAME,
        "manufacturer": APP_NAME,
        "model": "RTSP-Wildkamera",
        "sw_version": APP_VERSION,
    }
    common = {
        "state_topic": topics["state"],
        "json_attributes_topic": topics["state"],
        "availability_topic": topics["availability"],
        "device": device,
    }
    sensors = [
        (
            "last_species",
            {
                "name": "Letzte Art",
                "unique_id": "wildwacht_last_species",
                "value_template": "{{ value_json.last_species }}",
                "icon": "mdi:deer",
            },
        ),
        (
            "last_event",
            {
                "name": "Letztes Ereignis",
                "unique_id": "wildwacht_last_event",
                "value_template": "{{ value_json.last_event }}",
                "device_class": "timestamp",
                "icon": "mdi:camera",
            },
        ),
        (
            "last_confidence",
            {
                "name": "Letzte Konfidenz",
                "unique_id": "wildwacht_last_confidence",
                "value_template": "{{ (value_json.last_confidence | float(0) * 100) | round(0) }}",
                "unit_of_measurement": "%",
                "state_class": "measurement",
                "icon": "mdi:brain",
            },
        ),
        (
            "events_today",
            {
                "name": "Ereignisse heute",
                "unique_id": "wildwacht_events_today",
                "value_template": "{{ value_json.events_today }}",
                "state_class": "measurement",
                "icon": "mdi:counter",
            },
        ),
        (
            "events_total",
            {
                "name": "Ereignisse gesamt",
                "unique_id": "wildwacht_events_total",
                "value_template": "{{ value_json.events_total }}",
                "state_class": "total_increasing",
                "icon": "mdi:counter",
            },
        ),
        (
            "cameras_online",
            {
                "name": "Kameras online",
                "unique_id": "wildwacht_cameras_online",
                "value_template": "{{ value_json.cameras_online }}",
                "state_class": "measurement",
                "icon": "mdi:video",
            },
        ),
    ]
    messages: list[tuple[str, str]] = []
    for object_id, config in sensors:
        payload = {**config, **common}
        topic = f"{disc_prefix}/sensor/wildwacht/{object_id}/config"
        messages.append((topic, json.dumps(payload, ensure_ascii=False)))
    return messages


class MqttPublisher:
    """Dünner MQTT-Wrapper um paho-mqtt (mit injizierbarem Client für Tests)."""

    def __init__(self, client_factory: Callable[..., Any] | None = None):
        self._client_factory = client_factory
        self._client: Any = None
        self._config_key: tuple | None = None
        self._prefix = "wildwacht"
        self._avail_topic = "wildwacht/availability"
        self._discovery_enabled = True
        self.last_error = ""

    @staticmethod
    def _key(settings: dict[str, Any]) -> tuple:
        return (
            str(settings.get("notify_mqtt_host") or "").strip(),
            int(settings.get("notify_mqtt_port") or 1883),
            str(settings.get("notify_mqtt_username") or "").strip(),
            str(settings.get("notify_mqtt_password") or ""),
            str(settings.get("notify_mqtt_prefix") or "wildwacht"),
            str(settings.get("notify_mqtt_discovery_prefix") or "homeassistant"),
            bool(settings.get("notify_mqtt_discovery", True)),
        )

    def is_connected(self) -> bool:
        if self._client is None:
            return False
        try:
            return bool(self._client.is_connected())
        except Exception:  # noqa: BLE001
            return True

    def _make_client(self, settings: dict[str, Any]):
        if self._client_factory is not None:
            return self._client_factory(settings)
        import paho.mqtt.client as mqtt  # lazy, damit Tests ohne paho laufen

        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"wildwacht-{uuid.uuid4().hex[:8]}",
        )
        username = str(settings.get("notify_mqtt_username") or "").strip()
        if username:
            client.username_pw_set(
                username, str(settings.get("notify_mqtt_password") or "")
            )
        if hasattr(client, "connect_timeout"):
            client.connect_timeout = 4
        return client

    def configure(self, settings: dict[str, Any]) -> bool:
        host = str(settings.get("notify_mqtt_host") or "").strip()
        if not host:
            self.disconnect()
            return False
        key = self._key(settings)
        if self._client is not None and self._config_key == key:
            return self.is_connected()
        self.disconnect()
        topics = mqtt_topics(settings)
        self._prefix = topics["prefix"]
        self._avail_topic = topics["availability"]
        self._discovery_enabled = bool(settings.get("notify_mqtt_discovery", True))
        client = self._make_client(settings)
        client.will_set(self._avail_topic, "offline", retain=True)
        port = int(settings.get("notify_mqtt_port") or 1883)
        try:
            client.connect(host, port, keepalive=60)
            client.loop_start()
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"MQTT nicht erreichbar: {exc}"
            try:
                client.loop_stop()
            except Exception:  # noqa: BLE001
                pass
            raise NotificationError(self.last_error) from exc
        # Kurz auf das CONNACK warten – sonst schlägt ein sofortiger Publish
        # (z. B. beim Testen der Kanäle) je nach Timing fehl.
        connected = False
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                if client.is_connected():
                    connected = True
                    break
            except Exception:  # noqa: BLE001
                connected = True
                break
            time.sleep(0.02)
        if not connected:
            self.last_error = "MQTT-Verbindung nicht bestätigt"
            try:
                client.loop_stop()
            except Exception:  # noqa: BLE001
                pass
            raise NotificationError(self.last_error)
        self._client = client
        self._config_key = key
        self.last_error = ""
        self._publish_raw(self._avail_topic, "online", retain=True)
        if self._discovery_enabled:
            for topic, payload in discovery_messages(settings):
                self._publish_raw(topic, payload, retain=True)
        return True

    def disconnect(self) -> None:
        client = self._client
        self._client = None
        self._config_key = None
        if client is None:
            return
        try:
            self._publish_raw(self._avail_topic, "offline", retain=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            client.disconnect()
        except Exception:  # noqa: BLE001
            pass
        try:
            client.loop_stop()
        except Exception:  # noqa: BLE001
            pass

    def _publish_raw(self, topic: str, payload: str, retain: bool = False) -> bool:
        client = self._client
        if client is None:
            return False
        try:
            info = client.publish(topic, payload, retain=retain)
            rc = getattr(info, "rc", None)
            if rc is None and isinstance(info, tuple):
                rc = info[0]
            return rc in (None, 0)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"MQTT publish: {exc}"
            log.warning("MQTT publish fehlgeschlagen: %s", exc)
            return False

    def publish_event(self, settings: dict[str, Any], event: dict) -> bool:
        if not self.is_connected():
            return False
        topics = mqtt_topics(settings)
        public_url = str(settings.get("notify_public_url") or "").strip()
        payload = json.dumps(
            event_payload(event, public_url), ensure_ascii=False
        )
        return self._publish_raw(topics["event"], payload, retain=False)

    def publish_state(self, settings: dict[str, Any], state: dict) -> bool:
        if not self.is_connected():
            return False
        topics = mqtt_topics(settings)
        return self._publish_raw(
            topics["state"], json.dumps(state, ensure_ascii=False), retain=True
        )

    def publish_discovery(self, settings: dict[str, Any]) -> bool:
        if not self.is_connected():
            return False
        ok = True
        for topic, payload in discovery_messages(settings):
            ok = self._publish_raw(topic, payload, retain=True) and ok
        return ok


def _local_midnight_iso() -> str:
    local_now = datetime.now().astimezone()
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_state(db: Database, manager: Any = None) -> dict:
    last = db.last_animal_event() or {}
    cameras_online = 0
    cameras_total = 0
    try:
        cameras = db.list_cameras()
        cameras_total = len(cameras)
        if manager is not None:
            cameras_online = sum(
                1
                for cam in cameras
                if manager.camera_status(cam).get("state") == "online"
            )
    except Exception:  # noqa: BLE001
        pass
    return {
        "last_species": last.get("species_de") or "",
        "last_species_en": last.get("species_en") or "",
        "last_scientific_name": last.get("scientific_name") or "",
        "last_event": last.get("started_at") or "",
        "last_confidence": float(last.get("confidence") or 0.0),
        "last_camera": last.get("camera_name") or "",
        "events_today": db.count_events(since=_local_midnight_iso()),
        "events_total": db.count_events(),
        "cameras_total": cameras_total,
        "cameras_online": cameras_online,
        "app": APP_NAME,
        "version": APP_VERSION,
    }


class NotificationService:
    """Verarbeitet unbenachrichtigte Ereignisse und hält MQTT aktuell."""

    def __init__(
        self,
        db: Database,
        manager: Any = None,
        *,
        mqtt_publisher: MqttPublisher | None = None,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ):
        self.db = db
        self.manager = manager
        self.mqtt = mqtt_publisher or MqttPublisher()
        self._opener = opener
        self.last_error = ""
        self.last_run_at = 0.0
        self._last_state_publish = 0.0
        self._last_discovery_publish = 0.0
        self._send_lock = threading.Lock()

    def status(self, settings: dict[str, Any] | None = None) -> dict:
        settings = settings or self.db.get_settings()
        ntfy = bool(
            settings.get("notify_enabled") and settings.get("notify_ntfy_topic")
        )
        webhook = bool(
            settings.get("notify_enabled") and settings.get("notify_webhook_url")
        )
        mqtt_enabled = bool(
            settings.get("notify_mqtt_enabled") and settings.get("notify_mqtt_host")
        )
        return {
            "enabled": bool(settings.get("notify_enabled")),
            "ntfy": ntfy,
            "webhook": webhook,
            "mqtt": mqtt_enabled,
            "mqtt_connected": bool(mqtt_enabled and self.mqtt.is_connected()),
            "last_error": self.last_error or self.mqtt.last_error,
            "notify_errors": self.db.count_notified_errors(),
        }

    def _ensure_mqtt(self, settings: dict[str, Any]) -> bool:
        if not (settings.get("notify_mqtt_enabled") and settings.get("notify_mqtt_host")):
            self.mqtt.disconnect()
            return False
        try:
            self.mqtt.configure(settings)
            return self.mqtt.is_connected()
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"MQTT: {exc}"
            log.warning("MQTT-Verbindung fehlgeschlagen: %s", exc)
            return False

    def _publish_state_if_due(self, settings: dict[str, Any], force: bool = False) -> None:
        if not self.mqtt.is_connected():
            return
        now = time.monotonic()
        if force or now - self._last_state_publish >= 30:
            state = build_state(self.db, self.manager)
            self.mqtt.publish_state(settings, state)
            self._last_state_publish = now
        if force or now - self._last_discovery_publish >= 300:
            self.mqtt.publish_discovery(settings)
            self._last_discovery_publish = now

    def _deliver(
        self, settings: dict[str, Any], event: dict, mqtt_ok: bool
    ) -> tuple[list[str], bool]:
        """Sendet ein Ereignis über alle aktiven Kanäle (ohne Filterprüfung)."""
        info_parts: list[str] = []
        had_errors = False
        if settings.get("notify_enabled"):
            if settings.get("notify_ntfy_topic"):
                try:
                    info_parts.append(
                        send_ntfy(settings, event, opener=self._opener)
                    )
                except Exception as exc:  # noqa: BLE001
                    had_errors = True
                    info_parts.append(f"FEHLER:ntfy:{exc}")
            if settings.get("notify_webhook_url"):
                try:
                    info_parts.append(
                        send_webhook(settings, event, opener=self._opener)
                    )
                except Exception as exc:  # noqa: BLE001
                    had_errors = True
                    info_parts.append(f"FEHLER:webhook:{exc}")
        if settings.get("notify_mqtt_enabled") and settings.get("notify_mqtt_host"):
            if mqtt_ok and self.mqtt.publish_event(settings, event):
                info_parts.append("mqtt:ok")
            else:
                had_errors = True
                info_parts.append("FEHLER:mqtt:nicht verbunden")
        return info_parts, had_errors

    def process_pending(self) -> int:
        with self._send_lock:
            settings = self.db.get_settings()
            mqtt_ok = self._ensure_mqtt(settings)
            events = self.db.unnotified_events(limit=50)
            processed = 0
            had_errors = False
            for event in events:
                info_parts: list[str] = []
                match = should_notify(event, settings)
                if match:
                    info_parts, errors = self._deliver(settings, event, mqtt_ok)
                    had_errors = had_errors or errors
                    if settings.get("notify_enabled") and not info_parts:
                        info_parts = ["kein Kanal konfiguriert"]
                elif settings.get("notify_enabled"):
                    info_parts = ["gefiltert"]
                self.db.mark_event_notified(int(event["id"]), "; ".join(info_parts))
                processed += 1
            self._publish_state_if_due(settings, force=processed > 0)
            self.last_error = (
                "Mindestens eine Benachrichtigung ist fehlgeschlagen" if had_errors else ""
            )
            self.last_run_at = time.time()
            return processed

    def notify_event(self, event_id: int) -> dict:
        """Sendet ein bestehendes Ereignis manuell erneut (ignoriert Filter)."""
        event = self.db.get_event(event_id)
        if event is None:
            raise NotificationError("Ereignis nicht gefunden")
        if event.get("ai_status") in {"pending", "capturing"}:
            raise NotificationError("Ereignis wird noch analysiert")
        settings = self.db.get_settings()
        has_http = bool(
            settings.get("notify_enabled")
            and (
                str(settings.get("notify_ntfy_topic") or "").strip()
                or str(settings.get("notify_webhook_url") or "").strip()
            )
        )
        has_mqtt = bool(
            settings.get("notify_mqtt_enabled")
            and str(settings.get("notify_mqtt_host") or "").strip()
        )
        if not (has_http or has_mqtt):
            raise NotificationError(
                "Keine Benachrichtigungskanäle aktiv (ntfy/Webhook/MQTT konfigurieren und aktivieren)."
            )
        with self._send_lock:
            mqtt_ok = self._ensure_mqtt(settings)
            info_parts, had_errors = self._deliver(settings, event, mqtt_ok)
            self.db.mark_event_notified(event_id, "; ".join(info_parts))
            self._publish_state_if_due(settings, force=True)
            self.last_error = (
                "Mindestens eine Benachrichtigung ist fehlgeschlagen" if had_errors else ""
            )
            self.last_run_at = time.time()
            return {"results": info_parts, "ok": bool(info_parts) and not had_errors}

    def test_channels(self, settings: dict[str, Any] | None = None) -> list[dict]:
        settings = settings or self.db.get_settings()
        results: list[dict] = []
        event = {
            "id": 0,
            "camera_id": 0,
            "camera_name": "Testkamera",
            "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "category": "animal",
            "species_de": "Reh",
            "species_en": "european roe deer",
            "scientific_name": "Capreolus capreolus",
            "confidence": 0.9,
            "motion_score": 0.03,
            "ai_status": "analyzed",
            "snapshot": "",
            "clip": "",
        }
        if str(settings.get("notify_ntfy_topic") or "").strip():
            try:
                results.append({"channel": "ntfy", "ok": True, "message": send_ntfy(settings, event, opener=self._opener)})
            except Exception as exc:  # noqa: BLE001
                results.append({"channel": "ntfy", "ok": False, "message": str(exc)[:300]})
        if str(settings.get("notify_webhook_url") or "").strip():
            try:
                results.append({"channel": "webhook", "ok": True, "message": send_webhook(settings, event, opener=self._opener)})
            except Exception as exc:  # noqa: BLE001
                results.append({"channel": "webhook", "ok": False, "message": str(exc)[:300]})
        if str(settings.get("notify_mqtt_host") or "").strip():
            temp = MqttPublisher(client_factory=self.mqtt._client_factory)
            try:
                temp.configure(settings)
                ok = temp.publish_event(settings, event)
                temp.publish_state(settings, build_state(self.db, self.manager))
                temp.disconnect()
                results.append(
                    {
                        "channel": "mqtt",
                        "ok": bool(ok),
                        "message": "MQTT:ok" if ok else "MQTT-Nachricht konnte nicht gesendet werden",
                    }
                )
            except Exception as exc:  # noqa: BLE001
                try:
                    temp.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                results.append({"channel": "mqtt", "ok": False, "message": str(exc)[:300]})
        if not results:
            results.append(
                {
                    "channel": "none",
                    "ok": False,
                    "message": "Kein Kanal konfiguriert (ntfy-Topic, Webhook-URL oder MQTT-Host eintragen).",
                }
            )
        return results


class NotificationWorker(threading.Thread):
    """Hintergrund-Thread: Ereignisse versenden + MQTT-Verbindung halten."""

    def __init__(
        self,
        service: NotificationService,
        *,
        poll_interval: float = 1.0,
        stop_event: threading.Event | None = None,
    ):
        super().__init__(name="wildwacht-notify", daemon=True)
        self.service = service
        self.poll_interval = poll_interval
        self._stop_event = stop_event or threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.service.process_pending()
            except Exception:  # noqa: BLE001 - Worker darf nicht sterben
                log.exception("Fehler im Benachrichtigungs-Worker")
            self._stop_event.wait(self.poll_interval)
        try:
            self.service.mqtt.disconnect()
        except Exception:  # noqa: BLE001
            pass
