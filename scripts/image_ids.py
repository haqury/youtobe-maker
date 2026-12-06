"""Номера кадров 01 и 01.1 и длина растворения при смене."""

from __future__ import annotations

import re
from pathlib import Path

IMAGE_FILE_RE = re.compile(r"^(\d{2}(?:\.\d+)?)")
WHOLE_FADE_SEC = 1.5
STEP_FADE_SEC = 0.45
SAME_FADE_SEC = 0.5


def normalize_image_id(raw: str) -> str:
    text = str(raw).strip()
    whole, dot, frac = text.partition(".")
    number = f"{int(whole):02d}"
    if not dot or not frac:
        return number
    return f"{number}.{int(frac)}"


def image_id_from_path(path: Path) -> str | None:
    match = IMAGE_FILE_RE.match(path.name)
    if not match:
        return None
    return normalize_image_id(match.group(1))


def is_whole_image(image_id: str) -> bool:
    return "." not in image_id


def fade_seconds(
    prev_id: str,
    next_id: str,
    *,
    whole: float = WHOLE_FADE_SEC,
    step: float = STEP_FADE_SEC,
    same: float = SAME_FADE_SEC,
) -> float:
    """На целый кадр — длинное растворение. Шаг 01 → 01.1 короче. Тот же кадр — стык."""
    if not prev_id or not next_id or prev_id == next_id:
        return same
    if is_whole_image(next_id):
        return whole
    return step
