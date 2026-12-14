"""Таймкоды субтитров: речь по длине mp3, пауза без текста, кадр не двигает время."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from isekai_subtitles import (  # noqa: E402
    Cue,
    TargetCard,
    _burn_typeface,
    _glyph_width,
    build_cues,
    build_target_cards,
    burn_max_width,
    burn_subtitles_ass,
    fade_ms,
    ffmpeg_ass_filter,
    fit_burn_lines,
    fragment_path,
    load_translations,
    parse_srt,
    place_cues,
    render_ass,
    render_burn_ass,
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


def _timed_episode(tmp_path: Path, monkeypatch, plan: list[Step], lengths: dict[int, float]) -> Path:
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
    from isekai_config import load_isekai_settings, speech_pitch, speech_speed_bias
    from isekai_voice import _voices_for

    settings = load_isekai_settings(episode)
    voices = _voices_for(plan, settings)
    cache = episode / "audio_cache"
    cache.mkdir()
    durations: dict[str, float] = {}
    for index, seconds in lengths.items():
        path = fragment_path(
            cache, plan[index], voices, speech_speed_bias(settings), speech_pitch(settings)
        )
        assert path is not None
        path.write_bytes(b"x")
        durations[path.name] = seconds
    monkeypatch.setattr("isekai_subtitles.probe_duration", lambda path: durations[Path(path).name])
    return episode


def test_cards_cover_only_target_speech(tmp_path: Path, monkeypatch) -> None:
    scene = Line("004", "NARRATOR_NATIVE_en", 0.85, "Pausing halfway down the slope, you feel the night air.")
    target = Line("004", "NARRATOR_TARGET_es", 0.78, "La noche es calma y fresca.")
    gloss = Line("004", "NARRATOR_NATIVE_en_translate", 0.85, "The night is calm and cool.")
    repeat = Line("004", "NARRATOR_TARGET_es_repeat", 0.78, "La noche es calma y fresca.")
    plan = [
        Step(scene, 0.0, 1.0),
        Step(None, 1.5, 1.0),
        Step(target, 0.0, 1.0),
        Step(None, 2.0, 1.0),
        Step(gloss, 0.0, 1.0),
        Step(None, 1.5, 1.0),
        Step(repeat, 0.0, 1.0),
    ]
    episode = _timed_episode(
        tmp_path,
        monkeypatch,
        plan,
        {0: 8.0, 1: 1.5, 2: 4.0, 3: 2.0, 4: 2.5, 5: 1.5, 6: 3.0},
    )
    cards = build_target_cards(episode, plan, {"004": gloss.text})
    assert [card.target for card in cards] == [target.text, repeat.text]
    assert cards[0].translation == gloss.text
    assert cards[0].start == 9.5
    assert cards[0].end == 13.5
    assert cards[1].start == 19.5
    assert cards[1].end == 22.5
    assert scene.text not in cards[0].translation

    ass = render_ass(cards[:1], font_name="Georgia")
    assert r"\an5" in ass
    assert r"\fad(800,800)" in ass
    assert ",5,120,120,0,1" in ass
    assert "La noche es calma y fresca." in ass
    assert "The night is calm and cool." in ass
    assert "halfway" not in ass


def test_target_card_ends_when_phrase_ends(tmp_path: Path, monkeypatch) -> None:
    target = Line("013", "NARRATOR_TARGET_es", 0.78, "El agua del río corre despacio.")
    plan = [Step(target, 0.0, 0.9), Step(None, 2.0, 1.0)]
    episode = _timed_episode(tmp_path, monkeypatch, plan, {0: 4.0, 1: 2.0})
    cards = build_target_cards(episode, plan, {"013": "The river water runs slowly."})
    assert len(cards) == 1
    assert cards[0].translation == "The river water runs slowly."
    assert cards[0].start == 0
    assert cards[0].end == 4


def test_card_window_shifts_to_slice(tmp_path: Path, monkeypatch) -> None:
    target = Line("013", "NARRATOR_TARGET_es", 0.78, "El agua del río corre despacio.")
    plan = [Step(target, 0.0, 1.0), Step(None, 2.0, 1.0)]
    episode = _timed_episode(tmp_path, monkeypatch, plan, {0: 4.0, 1: 2.0})
    cards = build_target_cards(
        episode,
        plan,
        {"013": "The river water runs slowly."},
        window_start=1.0,
        window_end=5.0,
    )
    assert len(cards) == 1
    assert cards[0].start == 0
    assert cards[0].end == 3


def test_translation_lookup_ignores_scene_with_same_id(tmp_path: Path) -> None:
    episode = tmp_path / "EP01"
    episode.mkdir()
    (episode / "script.md").write_text(
        "\n".join(
            [
                "# EPISODE",
                "## BLOCK: ACT",
                "[004|NARRATOR_NATIVE_en|0.85] Long scene about the pier and the night air.",
                "[004|NARRATOR_TARGET_es|0.78] La noche es calma y fresca.",
                "[004|NARRATOR_NATIVE_en_translate|0.85] The night is calm and cool.",
                "## PLAYLIST_SEQUENCE",
                "PLAY: ACT (mode=full, repeat=1)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    assert load_translations(episode) == {"004": "The night is calm and cool."}


def test_burn_ass_comes_from_srt_not_audio(tmp_path: Path) -> None:
    episode = tmp_path / "EP01"
    episode.mkdir()
    (episode / "subtitles_bilingual.srt").write_text(
        "\n".join(
            [
                "1",
                "00:01:58,490 --> 00:02:02,330",
                "La noche tranquila cubre el muelle.",
                "",
                "2",
                "00:02:03,890 --> 00:02:06,290",
                "The quiet night covers the pier.",
                "",
                "3",
                "00:02:07,850 --> 00:02:31,950",
                "Tall date palms stand evenly along the eastern bank.",
                "Their curved fronds rustle once.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    cues = parse_srt((episode / "subtitles_bilingual.srt").read_text(encoding="utf-8"))
    assert [cue.text.split("\n")[0] for cue in cues] == [
        "La noche tranquila cubre el muelle.",
        "The quiet night covers the pier.",
        "Tall date palms stand evenly along the eastern bank.",
    ]
    assert "Their curved fronds rustle once." in cues[2].text
    shifted = place_cues(cues, lead_sec=8.5)
    assert abs(shifted[0].start - (118.490 + 8.5)) < 1e-6
    window = place_cues(cues, window_start=123.0, window_end=127.0)
    assert len(window) == 1
    assert abs(window[0].start - 0.890) < 1e-6
    assert window[0].text == "The quiet night covers the pier."

    long = (
        "Let the weight of the day settle quietly off your shoulders, "
        "and let both hands hang loose and open at your sides. "
        "Unclench your jaw and allow your breathing to find an easy, natural rhythm."
    )
    fitted, size = fit_burn_lines(long)
    assert size == 30
    assert len(fitted) >= 2
    font = _burn_typeface(size)
    assert all(_glyph_width(font, line) <= burn_max_width() for line in fitted)
    burned_long = render_burn_ass([Cue(0, 4, long)], font_name="Georgia")
    assert r"\N" in burned_long
    assert r"\fs" not in burned_long

    (episode / "script.md").write_text(
        "\n".join(
            [
                "# EPISODE",
                "## BLOCK: ACT",
                "[002|NARRATOR_NATIVE_en|0.85] Tall date palms stand evenly along the eastern bank.",
                "[002|NARRATOR_TARGET_es|0.78] La noche tranquila cubre el muelle.",
                "[002|NARRATOR_NATIVE_en_translate|0.85] The quiet night covers the pier.",
                "## PLAYLIST_SEQUENCE",
                "PLAY: ACT (mode=full, repeat=1)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    burned = burn_subtitles_ass(episode, lead_sec=8.5)
    assert burned is not None
    assert burned.name == "burned_subtitles.ass"
    ass = burned.read_text(encoding="utf-8")
    assert "Style: Card," in ass
    assert ",5,120,120,0,1" in ass
    assert r"\an5" in ass
    assert r"\fad(" in ass
    assert "La noche tranquila" in ass and "cubre el muelle." in ass
    assert "The quiet night covers the pier." in ass
    assert "Tall date palms" not in ass
    assert ass.count("Dialogue:") == 1
    assert (episode / "subtitles_bilingual.srt").read_text(encoding="utf-8").startswith("1\n")
    preview = render_burn_ass(cues[:1], font_name="Georgia")
    assert "La noche tranquila cubre el muelle." in preview


def test_fade_and_escape() -> None:
    assert fade_ms(6) == (800, 1100)
    assert fade_ms(1) == (200, 200)
    ass = render_ass([TargetCard(0, 4, "Hola {amigo}", "Hi")], font_name="Georgia")
    assert r"Hola \{amigo\}" in ass
    filt = ffmpeg_ass_filter(
        Path(r"C:\Users\haqury\youtobe-maker\channels\LumaDream(rus)LearnEnglish\target_cards.ass")
    )
    assert "subtitles='" in filt
    assert r"C\:/" in filt
    assert r"LumaDream\(rus\)" in filt
