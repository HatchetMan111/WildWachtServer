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
    "country": "DEU",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS cameras (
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

CREATE TABLE IF NOT EXISTS events (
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


def _event_row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    for key in ("reviewed", "false_positive"):
        data[key] = bool(data.get(key))
    try:
        alts = json.loads(data.get("alternatives") or "[]")
    except (TypeError, ValueError):
        alts = []
    data["alternatives"] = alts if isinstance(alts, list) else []
    return data


def _camera_row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    data["enabled"] = bool(data.get("enabled"))
    data["motion_sensitivity"] = float(data.get("motion_sensitivity") or 0.0015)
    data["cooldown_seconds"] = int(data.get("cooldown_seconds") or 20)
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
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, value),
                )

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
        return {
            "retention_days": retention,
            "clip_enabled": _text_to_bool(raw.get("clip_enabled", "true"), True),
            "clip_seconds": clip_seconds,
            "country": country,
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
    ) -> dict:
        ts = now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO cameras "
                "(name, location, rtsp_url, enabled, motion_sensitivity, "
                " cooldown_seconds, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name.strip(),
                    location.strip(),
                    rtsp_url.strip(),
                    1 if enabled else 0,
                    float(motion_sensitivity),
                    int(cooldown_seconds),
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
            "cooldown_seconds",
        ):
            if key not in updates or updates[key] is None:
                continue
            value = updates[key]
            if key == "enabled":
                value = 1 if value else 0
            elif key == "motion_sensitivity":
                value = float(value)
            elif key == "cooldown_seconds":
                value = int(value)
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
    ) -> dict:
        ts = now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO events "
                "(camera_id, camera_name, started_at, snapshot, motion_score, "
                " category, species_en, species_de, scientific_name, confidence, "
                " alternatives, ai_status, ai_error, reviewed, false_positive, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?)",
                (
                    int(camera_id),
                    camera_name,
                    started_at,
                    snapshot,
                    float(motion_score),
                    category,
                    species_en,
                    species_de,
                    scientific_name,
                    float(confidence),
                    json.dumps(alternatives or [], ensure_ascii=False),
                    ai_status,
                    ai_error,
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
        ):
            if key not in updates or updates[key] is None:
                continue
            value = updates[key]
            if key in {"reviewed", "false_positive"}:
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
                "MAX(started_at) AS last_seen "
                "FROM events WHERE false_positive = 0 AND species_de != '' "
                "GROUP BY species_de, species_en, scientific_name, category "
                "ORDER BY count DESC, species_de ASC"
            ).fetchall()
        return [dict(row) for row in rows]
