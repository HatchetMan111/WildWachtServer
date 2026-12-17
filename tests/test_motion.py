import numpy as np

from app.motion import DEFAULT_THRESHOLD, is_motion, motion_score


def test_identical_frames_have_zero_score():
    frame = np.zeros((120, 160), dtype=np.uint8)
    assert motion_score(frame, frame.copy()) == 0.0


def test_changed_region_fraction():
    a = np.zeros((120, 160), dtype=np.uint8)
    b = a.copy()
    b[0:60, 0:80] = 255  # 25 % der Fläche
    score = motion_score(a, b, pixel_delta=20)
    assert 0.24 <= score <= 0.26


def test_small_noise_below_pixel_delta_ignored():
    a = np.full((120, 160), 100, dtype=np.uint8)
    b = np.full((120, 160), 110, dtype=np.uint8)  # Änderung 10 < 20
    assert motion_score(a, b, pixel_delta=20) == 0.0


def test_is_motion_threshold():
    a = np.zeros((120, 160), dtype=np.uint8)
    b = a.copy()
    b[60:80, 60:80] = 255  # 400/19200 = 2,08 %
    detected, score = is_motion(a, b, threshold=DEFAULT_THRESHOLD, pixel_delta=20)
    assert detected is True
    assert score > DEFAULT_THRESHOLD
    detected2, _ = is_motion(a, b, threshold=0.5, pixel_delta=20)
    assert detected2 is False


def test_mismatched_shapes_return_zero():
    a = np.zeros((10, 10), dtype=np.uint8)
    b = np.zeros((20, 20), dtype=np.uint8)
    assert motion_score(a, b) == 0.0
    assert motion_score(None, b) == 0.0
