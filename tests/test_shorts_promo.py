"""План слайдов и снимок дефолтов Shorts. Без сети и без длинного рендера."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from shorts_promo import (  # noqa: E402
    seed_episode_shorts,
    slide_durations,
    subtitle_origin,
    wrap_lines,
)


def test_slides_cover_the_voice() -> None:
    durations, crossfade = slide_durations(4, 20.0, 0.0, 0.6)
    total = sum(durations) - 3 * crossfade
    assert abs(total - 20.0) < 0.05
    short, fade = slide_durations(3, 18.0, 2.0, 0.5)
    assert short[-1] >= short[0]
    assert abs(sum(short) - 2 * fade - 18.0) < 0.05
    only, no_fade = slide_durations(1, 12.0, 2.5, 0.6)
    assert only == [12.0]
    assert no_fade == 0.0


def test_wrap_and_safe_zone() -> None:
    lines = wrap_lines("Imagine you're lying in bed, letting the whole day fade away.", 24)
    assert len(lines) >= 2
    assert all(len(line) <= 24 or " " not in line for line in lines)
    top = subtitle_origin(4, 72, 0.9)
    assert top >= 240
    assert top + 4 * int(72 * 1.28) <= 1920 - 420


def test_each_playlist_keeps_its_own_shorts_text() -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        channel = root / "channels" / "Demo"
        playlist = channel / "playlists" / "S01_demo"
        episode = playlist / "episodes" / "EP01_room"
        episode.mkdir(parents=True)
        (channel / "shorts_defaults.json").write_text(
            json.dumps({"default_atmosphere_text": "Channel night."}),
            encoding="utf-8",
        )
        (playlist / "shorts_defaults.json").write_text(
            json.dumps({"default_atmosphere_text": "Playlist night.", "default_target_phrase": "La luna."}),
            encoding="utf-8",
        )
        seed_episode_shorts(episode)
        first = json.loads((episode / "episode_config.json").read_text(encoding="utf-8"))
        assert first["shorts"]["atmosphere_text"] == "Playlist night."
        assert first["shorts"]["target_phrase"] == "La luna."
        first["shorts"]["atmosphere_text"] = "Kept."
        (episode / "episode_config.json").write_text(json.dumps(first), encoding="utf-8")
        seed_episode_shorts(episode)
        again = json.loads((episode / "episode_config.json").read_text(encoding="utf-8"))
        assert again["shorts"]["atmosphere_text"] == "Kept."
