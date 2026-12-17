"""Einfache Bewegungsdetektion auf heruntergerechneten Graustufenbildern."""
from __future__ import annotations

import numpy as np

DEFAULT_PIXEL_DELTA = 20.0
DEFAULT_THRESHOLD = 0.0015


def motion_score(
    previous: np.ndarray,
    current: np.ndarray,
    pixel_delta: float = DEFAULT_PIXEL_DELTA,
) -> float:
    """Anteil der Pixel, die sich stärker als *pixel_delta* geändert haben.

    Erwartet zwei gleich große 2D-Arrays (Graustufen, 0–255). Rückgabe 0.0–1.0.
    """
    if previous is None or current is None:
        return 0.0
    a = np.asarray(previous)
    b = np.asarray(current)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    return float(np.count_nonzero(diff > pixel_delta) / diff.size)


def is_motion(
    previous: np.ndarray,
    current: np.ndarray,
    threshold: float = DEFAULT_THRESHOLD,
    pixel_delta: float = DEFAULT_PIXEL_DELTA,
) -> tuple[bool, float]:
    """Prüft, ob genug Pixel geändert sind. Liefert (erkannt, score)."""
    score = motion_score(previous, current, pixel_delta=pixel_delta)
    return score >= threshold, score
