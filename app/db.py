"""SQLite-Speicher für Kameras, Ereignisse und Einstellungen."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS: dict[str, str] = {
    "retention_days": "30",
    "clip_enabled": "true",
    "clip_seconds": "8",
    "clip_preroll_seconds": "2",
    "burst_frames": "3",
    "burst_interval_ms": "700",
    "drop_blank_events": "false",
    "storage_quota_mb": "0",
    "country": "DEU",
    "notify_enabled": "false",
    "notify_ntfy_server": "https://ntfy.sh",
    "notify_ntfy_topic": "",
    "notify_ntfy_token": "",
    "notify_public_url": "",
    "notify_webhook_url": "",
    "notify_webhook_secret": "",
    "notify_mqtt_enabled": "false",
    "notify_mqtt_host": "",
    "notify_mqtt_port": "1883",
    "notify_mqtt_username": "",
    "notify_mqtt_password": "",
    "notify_mqtt_prefix": "wildwacht",
    "notify_mqtt_discovery_prefix": "homeassistant",
    "notify_mqtt_discovery": "true",
    "notify_categories": "animal",
    "notify_species": "",
    "notify_min_confidence": "0.0",
}

NOTIFY_CATEGORIES_ALLOWED = {"animal", "person", "vehicle", "blank", "unknown"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS cameras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    rtsp_url TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    motion_sensitivity REAL NOT NULL DEFAULT 0.0015,
    night_sensitivity REAL,
    cooldown_seconds INTEGER NOT NULL DEFAULT 20,
    night_cooldown_seconds INTEGER,
    motion_zones TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    camera_name TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    snapshot TEXT NOT NULL DEFAULT '',
    clip TEXT NOT NULL DEFAULT '',
    frames TEXT NOT NULL DEFAULT '[]',
    motion_score REAL NOT NULL DEFAULT 0,
    motion_bbox TEXT NOT NULL DEFAULT '',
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
    manual_override INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 1,
    notify_info TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_started_at ON events(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_camera ON events(camera_id);
CREATE INDEX IF NOT EXISTS idx_events_ai_status ON events(ai_status);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now_iso() -> str:
    """Aktueller UTC-Zeitstempel im Format 2026-12-17T18:30:00Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _bool_to_text(value: bool) -> str:
    return "true" if value else "false"


def _text_to_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on", "ja"}


def normalize_motion_zones(zones: Any) -> list[dict[str, float]]:
    """Bereinigt Bewegungszonen: Liste normierter Rechtecke {x,y,w,h} in 0..1."""
    result: list[dict[str, float]] = []
    if not isinstance(zones, list):
        return result
    for zone in zones[:20]:
        if not isinstance(zone, dict):
            continue
        try:
            x = float(zone.get("x", 0.0))
            y = float(zone.get("y", 0.0))
            w = float(zone.get("w", 0.0))
            h = float(zone.get("h", 0.0))
        except (TypeError, ValueError):
            continue
        x = min(1.0, max(0.0, x))
        y = min(1.0, max(0.0, y))
        w = min(1.0 - x, max(0.0, w))
        h = min(1.0 - y, max(0.0, h))
        if w <= 0.01 or h <= 0.01:
            continue
        result.append(
            {"x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4)}
        )
    return result


def _event_row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    for key in ("reviewed", "false_positive", "manual_override", "notified"):
        if key in data:
            data[key] = bool(data.get(key))
    for key in ("alternatives", "frames"):
        try:
            parsed = json.loads(data.get(key) or "[]")
        except (TypeError, ValueError):
            parsed = []
        data[key] = parsed if isinstance(parsed, list) else []
    if not data.get("frames") and data.get("snapshot"):
        data["frames"] = [data["snapshot"]]
    try:
        bbox = json.loads(data.get("motion_bbox") or "{}")
    except (TypeError, ValueError):
        bbox = None
    data["motion_bbox"] = bbox if isinstance(bbox, dict) and bbox else None
    return data


def _camera_row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    data["enabled"] = bool(data.get("enabled"))
    data["motion_sensitivity"] = float(data.get("motion_sensitivity") or 0.0015)
    data["cooldown_seconds"] = int(data.get("cooldown_seconds") or 20)
    data["night_sensitivity"] = (
        float(data["night_sensitivity"])
        if data.get("night_sensitivity") is not None
        else None
    )
    data["night_cooldown_seconds"] = (
        int(data["night_cooldown_seconds"])
        if data.get("night_cooldown_seconds") is not None
        else None
    )
    try:
        zones = json.loads(data.get("motion_zones") or "[]")
    except (TypeError, ValueError):
        zones = []
    data["motion_zones"] = normalize_motion_zones(zones)
    return data


class Database:
    """Kurze, thread-sichere SQLite-Zugriffsschicht."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, value),
                )

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Ergänzt neue Spalten in bestehenden Datenbanken (idempotent)."""
        migrations = {
            "cameras": {
                "night_sensitivity": "REAL",
                "night_cooldown_seconds": "INTEGER",
                "motion_zones": "TEXT NOT NULL DEFAULT '[]'",
            },
            "events": {
                "frames": "TEXT NOT NULL DEFAULT '[]'",
                "motion_bbox": "TEXT NOT NULL DEFAULT ''",
                "manual_override": "INTEGER NOT NULL DEFAULT 0",
                "notified": "INTEGER NOT NULL DEFAULT 1",
                "notify_info": "TEXT NOT NULL DEFAULT ''",
            },
        }
        for table, columns in migrations.items():
            existing = {
                row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    # ── Einstellungen ──────────────────────────────────────────────────────
    def get_settings(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        raw = dict(DEFAULT_SETTINGS)
        raw.update({row["key"]: row["value"] for row in rows})
        try:
            retention = max(1, int(raw.get("retention_days", "30")))
        except ValueError:
            retention = 30
        try:
            clip_seconds = min(60, max(1, int(raw.get("clip_seconds", "8"))))
        except ValueError:
            clip_seconds = 8
        country = (raw.get("country") or "DEU").strip().upper()
        if len(country) != 3 or not country.isalpha():
            country = "DEU"

        def _int(key: str, default: int, low: int, high: int) -> int:
            try:
                return min(high, max(low, int(raw.get(key, default))))
            except (TypeError, ValueError):
                return default

        def _float(key: str, default: float, low: float, high: float) -> float:
            try:
                return min(high, max(low, float(raw.get(key, default))))
            except (TypeError, ValueError):
                return default

        categories = [
            part.strip().lower()
            for part in str(raw.get("notify_categories", "animal")).split(",")
            if part.strip().lower() in NOTIFY_CATEGORIES_ALLOWED
        ]
        return {
            "retention_days": retention,
            "clip_enabled": _text_to_bool(raw.get("clip_enabled", "true"), True),
            "clip_seconds": clip_seconds,
            "clip_preroll_seconds": _int("clip_preroll_seconds", 2, 0, 10),
            "burst_frames": _int("burst_frames", 3, 1, 5),
            "burst_interval_ms": _int("burst_interval_ms", 700, 100, 5000),
            "drop_blank_events": _text_to_bool(raw.get("drop_blank_events", "false")),
            "storage_quota_mb": _int("storage_quota_mb", 0, 0, 10_000_000),
            "country": country,
            "notify_enabled": _text_to_bool(raw.get("notify_enabled", "false")),
            "notify_ntfy_server": str(raw.get("notify_ntfy_server") or "https://ntfy.sh").strip(),
            "notify_ntfy_topic": str(raw.get("notify_ntfy_topic") or "").strip(),
            "notify_ntfy_token": str(raw.get("notify_ntfy_token") or "").strip(),
            "notify_public_url": str(raw.get("notify_public_url") or "").strip().rstrip("/"),
            "notify_webhook_url": str(raw.get("notify_webhook_url") or "").strip(),
            "notify_webhook_secret": str(raw.get("notify_webhook_secret") or "").strip(),
            "notify_mqtt_enabled": _text_to_bool(raw.get("notify_mqtt_enabled", "false")),
            "notify_mqtt_host": str(raw.get("notify_mqtt_host") or "").strip(),
            "notify_mqtt_port": _int("notify_mqtt_port", 1883, 1, 65535),
            "notify_mqtt_username": str(raw.get("notify_mqtt_username") or "").strip(),
            "notify_mqtt_password": str(raw.get("notify_mqtt_password") or ""),
            "notify_mqtt_prefix": str(raw.get("notify_mqtt_prefix") or "wildwacht").strip().strip("/") or "wildwacht",
            "notify_mqtt_discovery_prefix": str(raw.get("notify_mqtt_discovery_prefix") or "homeassistant").strip().strip("/") or "homeassistant",
            "notify_mqtt_discovery": _text_to_bool(raw.get("notify_mqtt_discovery", "true"), True),
            "notify_categories": ",".join(categories) if categories else "animal",
            "notify_species": str(raw.get("notify_species") or "").strip(),
            "notify_min_confidence": _float("notify_min_confidence", 0.0, 0.0, 1.0),
        }

    def set_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS)
        with self._lock, self._connect() as conn:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                if isinstance(value, bool):
                    value = _bool_to_text(value)
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(value)),
                )
        return self.get_settings()

    # ── Kameras ────────────────────────────────────────────────────────────
    def list_cameras(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM cameras ORDER BY id").fetchall()
        return [_camera_row(row) for row in rows]

    def get_camera(self, camera_id: int) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM cameras WHERE id = ?", (camera_id,)
            ).fetchone()
        return _camera_row(row)

    def create_camera(
        self,
        *,
        name: str,
        rtsp_url: str,
        location: str = "",
        enabled: bool = True,
        motion_sensitivity: float = 0.0015,
        cooldown_seconds: int = 20,
        night_sensitivity: float | None = None,
        night_cooldown_seconds: int | None = None,
        motion_zones: list | None = None,
    ) -> dict:
        ts = now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO cameras "
                "(name, location, rtsp_url, enabled, motion_sensitivity, "
                " night_sensitivity, cooldown_seconds, night_cooldown_seconds, "
                " motion_zones, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name.strip(),
                    location.strip(),
                    rtsp_url.strip(),
                    1 if enabled else 0,
                    float(motion_sensitivity),
                    float(night_sensitivity) if night_sensitivity is not None else None,
                    int(cooldown_seconds),
                    int(night_cooldown_seconds)
                    if night_cooldown_seconds is not None
                    else None,
                    json.dumps(normalize_motion_zones(motion_zones or [])),
                    ts,
                    ts,
                ),
            )
            camera_id = cur.lastrowid
        camera = self.get_camera(int(camera_id))
        assert camera is not None
        return camera

    def update_camera(self, camera_id: int, updates: dict[str, Any]) -> dict | None:
        if not self.get_camera(camera_id):
            return None
        fields: list[str] = []
        values: list[Any] = []
        for key in (
            "name",
            "location",
            "rtsp_url",
            "enabled",
            "motion_sensitivity",
            "night_sensitivity",
            "cooldown_seconds",
            "night_cooldown_seconds",
            "motion_zones",
        ):
            if key not in updates:
                continue
            if updates[key] is None and key not in {
                "night_sensitivity",
                "night_cooldown_seconds",
            }:
                continue
            value = updates[key]
            if key == "enabled":
                value = 1 if value else 0
            elif key in {"motion_sensitivity", "night_sensitivity"}:
                value = float(value) if value is not None else None
            elif key in {"cooldown_seconds", "night_cooldown_seconds"}:
                value = int(value) if value is not None else None
            elif key == "motion_zones":
                value = json.dumps(normalize_motion_zones(value))
            else:
                value = str(value).strip()
            fields.append(f"{key} = ?")
            values.append(value)
        if not fields:
            return self.get_camera(camera_id)
        fields.append("updated_at = ?")
        values.append(now_iso())
        values.append(camera_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE cameras SET {', '.join(fields)} WHERE id = ?", values
            )
        return self.get_camera(camera_id)

    def delete_camera(self, camera_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))
            return cur.rowcount > 0

    # ── Ereignisse ─────────────────────────────────────────────────────────
    def create_event(
        self,
        *,
        camera_id: int,
        camera_name: str,
        started_at: str,
        snapshot: str,
        motion_score: float,
        ai_status: str = "pending",
        category: str = "unknown",
        species_en: str = "",
        species_de: str = "",
        scientific_name: str = "",
        confidence: float = 0.0,
        alternatives: list | None = None,
        ai_error: str = "",
        frames: list | None = None,
        motion_bbox: dict | None = None,
        notified: bool = False,
    ) -> dict:
        ts = now_iso()
        frame_list = list(frames) if frames is not None else ([snapshot] if snapshot else [])
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO events "
                "(camera_id, camera_name, started_at, snapshot, frames, motion_score, "
                " motion_bbox, category, species_en, species_de, scientific_name, confidence, "
                " alternatives, ai_status, ai_error, reviewed, false_positive, "
                " manual_override, notified, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?)",
                (
                    int(camera_id),
                    camera_name,
                    started_at,
                    snapshot,
                    json.dumps(frame_list, ensure_ascii=False),
                    float(motion_score),
                    json.dumps(motion_bbox, ensure_ascii=False) if motion_bbox else "",
                    category,
                    species_en,
                    species_de,
                    scientific_name,
                    float(confidence),
                    json.dumps(alternatives or [], ensure_ascii=False),
                    ai_status,
                    ai_error,
                    1 if notified else 0,
                    ts,
                ),
            )
            event_id = cur.lastrowid
        event = self.get_event(int(event_id))
        assert event is not None
        return event

    def get_event(self, event_id: int) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE id = ?", (event_id,)
            ).fetchone()
        return _event_row(row)

    def set_event_clip(self, event_id: int, clip: str, ended_at: str | None = None) -> None:
        with self._lock, self._connect() as conn:
            if ended_at:
                conn.execute(
                    "UPDATE events SET clip = ?, ended_at = ? WHERE id = ?",
                    (clip, ended_at, event_id),
                )
            else:
                conn.execute(
                    "UPDATE events SET clip = ? WHERE id = ?", (clip, event_id)
                )

    def update_event_status(self, event_id: int, ai_status: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE events SET ai_status = ? WHERE id = ?",
                (ai_status, event_id),
            )

    def add_event_frame(self, event_id: int, rel_path: str) -> None:
        rel_path = (rel_path or "").strip()
        if not rel_path:
            return
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT frames, snapshot FROM events WHERE id = ?", (event_id,)
            ).fetchone()
            if row is None:
                return
            try:
                frames = json.loads(row["frames"] or "[]")
            except (TypeError, ValueError):
                frames = []
            if not isinstance(frames, list):
                frames = []
            if rel_path not in frames:
                frames.append(rel_path)
            snapshot = row["snapshot"] or rel_path
            conn.execute(
                "UPDATE events SET frames = ?, snapshot = ? WHERE id = ?",
                (json.dumps(frames, ensure_ascii=False), snapshot, event_id),
            )

    def set_event_snapshot(self, event_id: int, rel_path: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE events SET snapshot = ? WHERE id = ?",
                (rel_path, int(event_id)),
            )

    def mark_event_notified(self, event_id: int, info: str = "") -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE events SET notified = 1, notify_info = ? WHERE id = ?",
                (info[:500], int(event_id)),
            )

    def unnotified_events(self, limit: int = 50) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE notified = 0 "
                "AND ai_status NOT IN ('pending', 'capturing') "
                "ORDER BY id ASC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_event_row(row) for row in rows]

    def count_notified_errors(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM events WHERE notified = 1 "
                "AND notify_info LIKE 'FEHLER:%'"
            ).fetchone()
        return int(row["c"])

    def update_event_ai(
        self,
        event_id: int,
        *,
        category: str,
        species_en: str,
        species_de: str,
        scientific_name: str,
        confidence: float,
        alternatives: list | None = None,
        ai_status: str = "analyzed",
        ai_error: str = "",
    ) -> dict | None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE events SET category = ?, species_en = ?, species_de = ?, "
                "scientific_name = ?, confidence = ?, alternatives = ?, "
                "ai_status = ?, ai_error = ? WHERE id = ?",
                (
                    category,
                    species_en,
                    species_de,
                    scientific_name,
                    float(confidence),
                    json.dumps(alternatives or [], ensure_ascii=False),
                    ai_status,
                    ai_error,
                    event_id,
                ),
            )
        return self.get_event(event_id)

    def update_event_review(self, event_id: int, updates: dict[str, Any]) -> dict | None:
        if not self.get_event(event_id):
            return None
        fields: list[str] = []
        values: list[Any] = []
        for key in (
            "reviewed",
            "false_positive",
            "category",
            "species_de",
            "species_en",
            "scientific_name",
            "confidence",
            "manual_override",
        ):
            if key not in updates or updates[key] is None:
                continue
            value = updates[key]
            if key in {"reviewed", "false_positive", "manual_override"}:
                value = 1 if value else 0
            elif key == "confidence":
                value = float(value)
            else:
                value = str(value).strip()
            fields.append(f"{key} = ?")
            values.append(value)
        if not fields:
            return self.get_event(event_id)
        values.append(event_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE events SET {', '.join(fields)} WHERE id = ?", values
            )
        return self.get_event(event_id)

    def delete_event(self, event_id: int) -> dict | None:
        event = self.get_event(event_id)
        if not event:
            return None
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
        return event

    def _event_filters(
        self,
        *,
        camera_id: int | None = None,
        category: str | None = None,
        species: str | None = None,
        reviewed: bool | None = None,
        false_positive: bool | None = None,
        since: str | None = None,
        until: str | None = None,
        q: str | None = None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        values: list[Any] = []
        if camera_id is not None:
            clauses.append("camera_id = ?")
            values.append(int(camera_id))
        if category:
            clauses.append("category = ?")
            values.append(category)
        if species:
            clauses.append("(species_de = ? OR species_en = ?)")
            values.extend([species, species])
        if reviewed is not None:
            clauses.append("reviewed = ?")
            values.append(1 if reviewed else 0)
        if false_positive is not None:
            clauses.append("false_positive = ?")
            values.append(1 if false_positive else 0)
        if since:
            clauses.append("started_at >= ?")
            values.append(since)
        if until:
            clauses.append("started_at <= ?")
            values.append(until)
        if q:
            like = f"%{q.strip()}%"
            clauses.append(
                "(species_de LIKE ? OR species_en LIKE ? OR camera_name LIKE ? "
                "OR scientific_name LIKE ?)"
            )
            values.extend([like, like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, values

    def list_events(
        self,
        *,
        camera_id: int | None = None,
        category: str | None = None,
        species: str | None = None,
        reviewed: bool | None = None,
        false_positive: bool | None = None,
        since: str | None = None,
        until: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        where, values = self._event_filters(
            camera_id=camera_id,
            category=category,
            species=species,
            reviewed=reviewed,
            false_positive=false_positive,
            since=since,
            until=until,
            q=q,
        )
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        with self._lock, self._connect() as conn:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS c FROM events {where}", values
                ).fetchone()["c"]
            )
            rows = conn.execute(
                f"SELECT * FROM events {where} ORDER BY started_at DESC, id DESC "
                f"LIMIT ? OFFSET ?",
                [*values, limit, offset],
            ).fetchall()
        return [_event_row(row) for row in rows], total

    def pending_events(self, limit: int = 1) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE ai_status = 'pending' "
                "ORDER BY id ASC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_event_row(row) for row in rows]

    def events_before(self, cutoff_iso: str) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE started_at < ? ORDER BY id",
                (cutoff_iso,),
            ).fetchall()
        return [_event_row(row) for row in rows]

    def oldest_events(self, limit: int = 200) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY started_at ASC, id ASC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_event_row(row) for row in rows]

    def blank_events_before(self, cutoff_iso: str, limit: int = 100) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE category = 'blank' AND started_at < ? "
                "ORDER BY id ASC LIMIT ?",
                (cutoff_iso, max(1, int(limit))),
            ).fetchall()
        return [_event_row(row) for row in rows]

    def cleanup_events(self, cutoff_iso: str) -> list[dict]:
        old = self.events_before(cutoff_iso)
        if not old:
            return []
        ids = [row["id"] for row in old]
        placeholders = ",".join("?" for _ in ids)
        with self._lock, self._connect() as conn:
            conn.execute(f"DELETE FROM events WHERE id IN ({placeholders})", ids)
        return old

    # ── Auswertungen ───────────────────────────────────────────────────────
    def count_events(self, since: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS c FROM events WHERE false_positive = 0"
        values: list[Any] = []
        if since:
            sql += " AND started_at >= ?"
            values.append(since)
        with self._lock, self._connect() as conn:
            return int(conn.execute(sql, values).fetchone()["c"])

    def count_species(self, since: str | None = None) -> int:
        sql = (
            "SELECT COUNT(DISTINCT species_de) AS c FROM events "
            "WHERE false_positive = 0 AND category = 'animal' AND species_de != ''"
        )
        values: list[Any] = []
        if since:
            sql += " AND started_at >= ?"
            values.append(since)
        with self._lock, self._connect() as conn:
            return int(conn.execute(sql, values).fetchone()["c"])

    def count_unreviewed(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM events "
                "WHERE false_positive = 0 AND reviewed = 0"
            ).fetchone()
        return int(row["c"])

    def last_animal_event(self) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE false_positive = 0 "
                "AND category = 'animal' AND species_de != '' "
                "ORDER BY started_at DESC, id DESC LIMIT 1"
            ).fetchone()
        return _event_row(row)

    def recent_events(self, limit: int = 8) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE false_positive = 0 "
                "ORDER BY started_at DESC, id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_event_row(row) for row in rows]

    def top_species(self, limit: int = 6, since: str | None = None) -> list[dict]:
        sql = (
            "SELECT species_de, species_en, category, COUNT(*) AS count "
            "FROM events WHERE false_positive = 0 AND species_de != '' "
            "AND category != 'unknown'"
        )
        values: list[Any] = []
        if since:
            sql += " AND started_at >= ?"
            values.append(since)
        sql += " GROUP BY species_de, species_en, category ORDER BY count DESC, species_de ASC LIMIT ?"
        values.append(max(1, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, values).fetchall()
        return [dict(row) for row in rows]

    def daily_counts(self, since_iso: str, days: int = 7) -> list[dict]:
        """Ereignisse pro lokalem Kalendertag (letzte *days* Tage)."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT started_at FROM events WHERE false_positive = 0 "
                "AND started_at >= ?",
                (since_iso,),
            ).fetchall()
        today = datetime.now().astimezone().date()
        buckets: dict[str, int] = {}
        for offset in range(days - 1, -1, -1):
            day = today - timedelta(days=offset)
            buckets[day.isoformat()] = 0
        for row in rows:
            dt = parse_iso(row["started_at"])
            if not dt:
                continue
            key = dt.astimezone().date().isoformat()
            if key in buckets:
                buckets[key] += 1
        return [{"date": day, "count": count} for day, count in buckets.items()]

    def species_summary(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT species_de, species_en, scientific_name, category, "
                "COUNT(*) AS count, MIN(started_at) AS first_seen, "
                "MAX(started_at) AS last_seen, "
                "AVG(confidence) AS avg_confidence "
                "FROM events WHERE false_positive = 0 AND species_de != '' "
                "GROUP BY species_de, species_en, scientific_name, category "
                "ORDER BY count DESC, species_de ASC"
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["avg_confidence"] = round(float(item.get("avg_confidence") or 0), 3)
            except (TypeError, ValueError):
                item["avg_confidence"] = 0.0
            result.append(item)
        return result

    def species_detail(self, species_de: str, category: str | None = None) -> dict | None:
        with self._lock, self._connect() as conn:
            clauses = ["false_positive = 0", "species_de = ?"]
            values: list[Any] = [species_de]
            if category:
                clauses.append("category = ?")
                values.append(category)
            where = " AND ".join(clauses)
            summary = conn.execute(
                "SELECT species_de, species_en, scientific_name, category, "
                "COUNT(*) AS count, MIN(started_at) AS first_seen, "
                "MAX(started_at) AS last_seen, AVG(confidence) AS avg_confidence "
                f"FROM events WHERE {where} "
                "GROUP BY species_de, species_en, scientific_name, category "
                "ORDER BY count DESC LIMIT 1",
                values,
            ).fetchone()
            if summary is None:
                return None
            rows = conn.execute(
                "SELECT * FROM events WHERE " + where + " "
                "ORDER BY started_at DESC, id DESC LIMIT 24",
                values,
            ).fetchall()
        item = dict(summary)
        events = [_event_row(row) for row in rows]
        events = [e for e in events if e]
        best = max(
            (e for e in events if e.get("snapshot")),
            key=lambda e: (float(e.get("confidence") or 0), e.get("started_at") or ""),
            default=events[0] if events else None,
        )
        item["avg_confidence"] = round(float(item.get("avg_confidence") or 0), 3)
        item["events"] = events
        item["best_event"] = best
        return item
