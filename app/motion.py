"""Bewegungsdetektion auf heruntergerechneten Graustufenbildern + Zonen."""
from __future__ import annotations

from typing import Any

import numpy as np

DEFAULT_PIXEL_DELTA = 20.0
DEFAULT_THRESHOLD = 0.0015

# Schwellwerte für die automatische Tag/Nacht-Erkennung (IR-Bilder sind
# dunkel oder nahezu farblos).
NIGHT_BRIGHTNESS_THRESHOLD = 45.0
NIGHT_CHROMA_THRESHOLD = 10.0


def zone_mask(zones: list[dict[str, Any]] | None, height: int, width: int):
    """Baut eine boolesche Maske (height×width) aus normierten Rechtecken.

    Liefert None, wenn keine gültigen Zonen definiert sind (= ganze Fläche).
    """
    if not zones or height <= 0 or width <= 0:
        return None
    mask = np.zeros((height, width), dtype=bool)
    found = False
    for zone in zones:
        if not isinstance(zone, dict):
            continue
        try:
            x = float(zone.get("x", 0.0))
            y = float(zone.get("y", 0.0))
            w = float(zone.get("w", 0.0))
            h = float(zone.get("h", 0.0))
        except (TypeError, ValueError):
            continue
        x0 = max(0, min(width, int(round(x * width))))
        y0 = max(0, min(height, int(round(y * height))))
        x1 = max(0, min(width, int(round((x + w) * width))))
        y1 = max(0, min(height, int(round((y + h) * height))))
        if x1 - x0 >= 1 and y1 - y0 >= 1:
            mask[y0:y1, x0:x1] = True
            found = True
    return mask if found else None


def motion_score(
    previous: np.ndarray,
    current: np.ndarray,
    pixel_delta: float = DEFAULT_PIXEL_DELTA,
    zones: list[dict[str, Any]] | None = None,
) -> float:
    """Anteil der Pixel, die sich stärker als *pixel_delta* geändert haben.

    Erwartet zwei gleich große 2D-Arrays (Graustufen, 0–255). Rückgabe 0.0–1.0.
    Sind *zones* gesetzt, wird nur die Vereinigung der Zonen betrachtet und der
    Anteil auf deren Fläche bezogen.
    """
    if previous is None or current is None:
        return 0.0
    a = np.asarray(previous)
    b = np.asarray(current)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    changed = diff > pixel_delta
    mask = zone_mask(zones, a.shape[0], a.shape[1])
    if mask is not None:
        total = int(mask.sum())
        if total <= 0:
            return 0.0
        return float(np.count_nonzero(changed & mask) / total)
    return float(np.count_nonzero(changed) / diff.size)


def motion_bbox(
    previous: np.ndarray,
    current: np.ndarray,
    pixel_delta: float = DEFAULT_PIXEL_DELTA,
    zones: list[dict[str, Any]] | None = None,
) -> dict[str, float] | None:
    """Normierte Bounding-Box der geänderten Pixel (x, y, w, h in 0–1).

    Berücksichtigt wie die Bewegungsstärke nur die Zonen (falls gesetzt).
    Liefert None, wenn keine Änderung erkannt wurde.
    """
    if previous is None or current is None:
        return None
    a = np.asarray(previous)
    b = np.asarray(current)
    if a.shape != b.shape or a.ndim != 2 or a.size == 0:
        return None
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    changed = diff > pixel_delta
    mask = zone_mask(zones, a.shape[0], a.shape[1])
    if mask is not None:
        changed = changed & mask
    ys, xs = np.nonzero(changed)
    if xs.size == 0:
        return None
    height, width = a.shape[0], a.shape[1]
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return {
        "x": round(x0 / width, 4),
        "y": round(y0 / height, 4),
        "w": round((x1 - x0 + 1) / width, 4),
        "h": round((y1 - y0 + 1) / height, 4),
    }


def is_motion(
    previous: np.ndarray,
    current: np.ndarray,
    threshold: float = DEFAULT_THRESHOLD,
    pixel_delta: float = DEFAULT_PIXEL_DELTA,
    zones: list[dict[str, Any]] | None = None,
) -> tuple[bool, float]:
    """Prüft, ob genug Pixel geändert sind. Liefert (erkannt, score)."""
    score = motion_score(previous, current, pixel_delta=pixel_delta, zones=zones)
    return score >= threshold, score


def is_night_frame(
    frame: Any,
    brightness_threshold: float = NIGHT_BRIGHTNESS_THRESHOLD,
    chroma_threshold: float = NIGHT_CHROMA_THRESHOLD,
) -> bool:
    """Heuristik: dunkles oder nahezu farbloses Bild = Nacht/IR-Aufnahme.

    Erwartet ein BGR-Array (H×W×3) oder Graustufen-Array (H×W).
    """
    if frame is None:
        return False
    arr = np.asarray(frame)
    if arr.size == 0:
        return False
    if arr.ndim == 2:
        return float(arr.mean()) < brightness_threshold
    if arr.ndim != 3 or arr.shape[2] < 3:
        return False
    rgb = arr[..., :3].astype(np.float32)
    luma = 0.114 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.299 * rgb[..., 2]
    if float(luma.mean()) < brightness_threshold:
        return True
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    return float(chroma.mean()) < chroma_threshold
