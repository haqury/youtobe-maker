"""Шаги 01.1 читаются отдельно, переход на целый кадр длиннее шага."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from image_ids import fade_seconds, image_id_from_path, normalize_image_id  # noqa: E402
from isekai_voice import ImageCue, parse_script  # noqa: E402
from chain_stills import (  # noqa: E402
    apply_camera,
    camera_offsets,
    denoise_for,
    parent_of,
    read_plate_steps,
    region_mask,
    view_at,
)


def test_normalize_keeps_step() -> None:
    assert normalize_image_id("01") == "01"
    assert normalize_image_id("1.1") == "01.1"
    assert normalize_image_id("01.2") == "01.2"
    assert image_id_from_path(Path("01.1.jpg")) == "01.1"
    assert image_id_from_path(Path("02.jpg")) == "02"


def test_script_reads_decimal_image() -> None:
    text = """
## BLOCK: ACT
[IMAGE|01] open oak door
[IMAGE|01.1] From 01, subtle leftward shift
[IMAGE|02] brass lantern
"""
    blocks, _plays = parse_script(text)
    cues = [item for item in blocks["ACT"] if isinstance(item, ImageCue)]
    assert [item.image_id for item in cues] == ["01", "01.1", "02"]


def test_fade_is_long_only_onto_a_whole_plate() -> None:
    assert fade_seconds("01.3", "02") == 1.5
    assert fade_seconds("01", "02") == 1.5
    assert fade_seconds("01", "01.1") == 0.45
    assert fade_seconds("01.1", "01.2") == 0.45
    assert fade_seconds("01.1", "01.1") == 0.5


def test_parent_follows_the_from_line() -> None:
    assert parent_of("01.2", "From 01.1, two slow steps closer") == "01.1"
    assert parent_of("01.1", "From 01, subtle leftward shift") == "01"
    assert parent_of("01.2", "From 01") == "01"
    assert denoise_for("subtle leftward shift") == 0.22
    assert denoise_for("two slow steps closer") == 0.45


def test_fields_keep_the_whole_plate() -> None:
    text = """
[IMAGE|01.1] From 01
KEEP: open oak door, corner berth
CAMERA: pan left 6%
ADD: distant helmsman seen from behind
WHERE: far left edge, never covering the door
[IMAGE|01.2] From 01
KEEP: open oak door, corner berth
CAMERA: zoom in 14%
ADD: none
WHERE: none
"""
    steps = read_plate_steps(text)
    assert [step.image_id for step in steps] == ["01.1", "01.2"]
    assert steps[0].parent_id == "01"
    assert steps[1].parent_id == "01"
    assert steps[0].needs_paint()
    assert not steps[1].needs_paint()
    assert "berth" in steps[0].keep


def test_camera_zoom_keeps_the_frame_size() -> None:
    from PIL import Image

    source = Image.new("RGB", (200, 100), (20, 10, 5))
    source.paste(Image.new("RGB", (40, 40), (180, 140, 60)), (80, 30))
    zoomed = apply_camera(source, "zoom in 14%")
    assert zoomed.size == source.size
    mask = region_mask(source, "far left edge, never covering the door")
    assert mask.getpixel((2, 50)) == 255
    assert mask.getpixel((160, 50)) == 0
    rim = region_mask(source, "front beveled mahogany table rim nearest the viewer")
    assert rim.getpixel((100, 95)) == 255
    assert rim.getpixel((100, 40)) == 0


def test_view_slides_the_same_pixels() -> None:
    from PIL import Image

    source = Image.new("RGB", (100, 40), (0, 0, 0))
    source.paste(Image.new("RGB", (8, 8), (255, 0, 0)), (8, 16))
    moved = view_at(source, *camera_offsets("pan left 10%"))
    assert moved.size == source.size
    assert moved.getpixel((0, 0)) == (0, 0, 0)
    assert any(pixel[0] > 200 for pixel in moved.getdata())
    assert view_at(source, 0, 0, 0).getpixel((10, 20)) == (255, 0, 0)
