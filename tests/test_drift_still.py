"""Конструкция кадра не меняется, когда едет только газ."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from drift_still import paint_drift  # noqa: E402


def test_structure_pixels_stay_on_the_plate() -> None:
    plate = np.zeros((48, 64, 3), dtype=np.float32)
    plate[:, :] = (12, 18, 40)
    plate[16:32, 20:44] = (80, 140, 210)
    structure = np.ones(plate.shape[:2], dtype=bool)
    structure[16:32, 20:44] = False
    frame = paint_drift(plate, structure, plate, phase=1.2, amp_x=10, amp_y=6)
    assert np.array_equal(frame[structure], np.clip(plate[structure], 0, 255).astype(np.uint8))
    assert not np.array_equal(frame[~structure], np.clip(plate[~structure], 0, 255).astype(np.uint8))
