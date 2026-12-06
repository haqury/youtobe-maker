"""Промпты motion_prompts.md и петля LTX: последний кадр = исходная картинка."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from comfyui_client import build_workflow_prompt, load_motion_script, loop_prompt  # noqa: E402
from i2v_settings import I2V_PRESETS, cheap_loop_override, snap_ltx_frames  # noqa: E402

WORKFLOW = ROOT / "config" / "workflows" / "ltx_video_i2v.json"
EPISODE = (
    ROOT
    / "channels"
    / "LumaDreamLearnSpanish"
    / "playlists"
    / "S07_nights_of_ancient_egypt"
    / "episodes"
    / "EP01_nile_royal_barge"
    / "motion_prompts.md"
)


def test_episode_motion_file() -> None:
    motions, negative = load_motion_script(EPISODE)
    assert list(motions) == [f"{i:02d}" for i in range(1, 13)]
    assert "bronze braziers" in motions["01"]
    assert "camera shake" in negative
    text = loop_prompt(motions["07"])
    assert "last frame matches the first frame" in text


def test_workflow_pins_last_frame_to_the_same_image() -> None:
    prompt = build_workflow_prompt(
        WORKFLOW,
        image_name="04.jpg",
        prompt=loop_prompt("The linen sail breathes."),
        negative='fast pan, "shake"',
        seed=7,
        width=512,
        height=288,
        num_frames=17,
        ckpt_name="ltx-video-2b-v0.9.5.safetensors",
        steps=12,
        cfg=3.0,
        strength=0.92,
    )
    guide = prompt["13"]
    assert guide["class_type"] == "LTXVAddGuide"
    assert guide["inputs"]["image"] == ["3", "0"] or guide["inputs"]["image"] == ["3", 0]
    assert guide["inputs"]["frame_idx"] == -1
    assert guide["inputs"]["strength"] == 1.0
    assert prompt["3"]["inputs"]["image"] == "04.jpg"
    assert "last frame matches the first frame" in prompt["4"]["inputs"]["text"]
    assert "fast pan" in prompt["5"]["inputs"]["text"]
    assert prompt["10"]["inputs"]["latent_image"][0] == "13"
    assert prompt["6"]["inputs"]["length"] == 17


def test_cheap_loop_only_without_explicit_cli() -> None:
    assert snap_ltx_frames(18) == 17
    assert snap_ltx_frames(49) == 49
    assert snap_ltx_frames(240) == 241
    assert I2V_PRESETS["sec10"]["num_frames"] == 241
    assert I2V_PRESETS["sec10q"]["width"] == 768
    assert I2V_PRESETS["sec10q"]["num_frames"] == 241
    cheap = cheap_loop_override(
        motion_file=True,
        preset="balance",
        cli_width=0,
        cli_frames=0,
        cli_steps=0,
    )
    assert cheap is not None
    assert cheap["num_frames"] == 17
    assert cheap["width"] == 512
    assert (
        cheap_loop_override(
            motion_file=True,
            preset="sec10",
            cli_width=0,
            cli_frames=0,
            cli_steps=0,
        )
        is None
    )
    assert (
        cheap_loop_override(
            motion_file=True,
            preset="quality",
            cli_width=0,
            cli_frames=0,
            cli_steps=0,
        )
        is None
    )
    assert (
        cheap_loop_override(
            motion_file=True,
            preset="balance",
            cli_width=0,
            cli_frames=49,
            cli_steps=0,
        )
        is None
    )
