"""Таймкоды субтитров: речь по длине mp3, пауза без текста, кадр не двигает время."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from isekai_subtitles import (  # noqa: E402
    build_cues,
    fragment_path,
    render_srt,
    render_transcript,
    srt_timestamp,
    wrap_subtitle,
)
from isekai_voice import Line, Step


def test_timestamp_and_wrap() -> None:
    assert srt_timestamp(0) == "00:00:00,000"
    assert srt_timestamp(3661.25) == "01:01:01,250"
    short = "You close the oak door."
    assert wrap_subtitle(short) == short
    long = (
        "You rest your palm on the heavy iron latch and feel the slow lift of the wooden floor "
        "under your feet."
    )
    wrapped = wrap_subtitle(long)
    assert "\n" in wrapped
    assert wrapped.count("\n") == 1
    assert "-->" not in wrapped


def test_cues_follow_playlist_audio(tmp_path: Path, monkeypatch) -> None:
    channel = tmp_path / "channels" / "demo"
    episode = channel / "episodes" / "EP01"
    episode.mkdir(parents=True)
    (channel / "channel_config.md").write_text(
        "MENTOR_NATIVE: en-US-BrianNeural\n"
        "MENTOR_TARGET: es-ES-AlvaroNeural\n"
        "SPEECH_SPEED_BIAS: 1\n"
        "SPEECH_PITCH: -4Hz\n",
        encoding="utf-8",
    )
    native = Line("001", "NARRATOR_NATIVE_en", 0.85, "You are here beside the door.")
    target = Line("004", "NARRATOR_TARGET_es", 0.78, "Estás aquí, junto a la puerta de roble.")
    plan = [
        Step(native, 0.0, 1.0),
        Step(None, 0.0, 1.0, "01"),
        Step(None, 1.5, 1.0),
        Step(target, 0.0, 0.82),
    ]
    from isekai_config import load_isekai_settings, speech_pitch, speech_speed_bias
    from isekai_voice import _voices_for

    settings = load_isekai_settings(episode)
    voices = _voices_for(plan, settings)
    cache = episode / "audio_cache"
    cache.mkdir()
    durations: dict[str, float] = {}
    for step, seconds in ((plan[0], 2.5), (plan[2], 1.5), (plan[3], 4.0)):
        path = fragment_path(cache, step, voices, speech_speed_bias(settings), speech_pitch(settings))
        assert path is not None
        path.write_bytes(b"x")
        durations[path.name] = seconds

    monkeypatch.setattr(
        "isekai_subtitles.probe_duration",
        lambda path: durations[Path(path).name],
    )
    cues = build_cues(episode, plan)
    assert [cue.text for cue in cues] == [native.text, target.text]
    assert cues[0].start == 0
    assert abs(cues[0].end - 2.5) < 1e-6
    assert abs(cues[1].start - 4.0) < 1e-6
    assert abs(cues[1].end - 8.0) < 1e-6
    shifted = build_cues(episode, plan, lead_sec=3)
    assert abs(shifted[0].start - 3) < 1e-6
    srt = render_srt(cues)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,500\n")
    assert "2\n00:00:04,000 --> 00:00:08,000\nEstás aquí" in srt
    transcript = render_transcript(cues)
    assert "IMAGE" not in transcript and "PAUSE" not in transcript
    assert transcript.splitlines() == [native.text, target.text]
