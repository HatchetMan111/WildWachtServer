"""Sichere Pfad-Auflösung und Datei-Helfer für Medien."""
from __future__ import annotations

from pathlib import Path


def media_file(media_dir: Path, relative: str) -> Path | None:
    """Liefert den sicheren Pfad unter media_dir oder None."""
    if not relative:
        return None
    base = Path(media_dir).resolve()
    candidate = (base / relative).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate


def unlink_event_files(media_dir: Path, event: dict) -> int:
    """Löscht Snapshot, Burst-Frames und Clip eines Ereignisses (best effort).

    Liefert die Summe der freigegebenen Bytes zurück.
    """
    relatives: list[str] = []
    for key in ("snapshot", "clip"):
        rel = event.get(key) or ""
        if rel:
            relatives.append(rel)
    for rel in event.get("frames") or []:
        if rel:
            relatives.append(str(rel))
    freed = 0
    for rel in dict.fromkeys(relatives):
        path = media_file(media_dir, rel)
        if path is not None:
            try:
                freed += path.stat().st_size
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return freed
