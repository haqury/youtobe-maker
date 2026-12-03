"""Готовый NN.mp4 занимает слот кадра: повтор ролика, не Ken Burns."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from isekai_video import (  # noqa: E402
    _ensure_clip,
    _motion_cache_path,
    encode_motion_clip,
    motion_video_for,
)


def test_motion_video_sits_beside_still(tmp_path: Path) -> None:
    still = tmp_path / "01.jpg"
    still.write_bytes(b"jpg")
    assert motion_video_for(still) is None
    motion = tmp_path / "01.mp4"
    motion.write_bytes(b"mp4")
    assert motion_video_for(still) == motion
    assert motion_video_for(motion) is None


def test_ensure_clip_loops_motion_not_ken_burns(tmp_path: Path, monkeypatch) -> None:
    still = tmp_path / "images" / "04.jpg"
    still.parent.mkdir()
    still.write_bytes(b"jpg")
    motion = still.with_suffix(".mp4")
    motion.write_bytes(b"mp4")
    cache = tmp_path / "cache"
    cache.mkdir()
    seen: dict[str, Path] = {}

    def fake_motion(video: Path, output: Path, fps: int = 24) -> bool:
        seen["video"] = video
        seen["fps"] = Path(str(fps))
        output.write_bytes(b"loop")
        return True

    def fake_still(*_args, **_kwargs) -> bool:
        raise AssertionError("Ken Burns не должен собираться, пока есть ролик кадра")

    monkeypatch.setattr("isekai_video.encode_motion_clip", fake_motion)
    monkeypatch.setattr("isekai_video.encode_image_clip", fake_still)
    clip = _ensure_clip(cache, still, 0, 24)
    assert clip == _motion_cache_path(cache, still, 24)
    assert clip.name == "04_loop.mp4"
    assert seen["video"] == motion


def test_encode_motion_skips_fresh_cache(tmp_path: Path) -> None:
    video = tmp_path / "02.mp4"
    video.write_bytes(b"v")
    output = tmp_path / "02_loop.mp4"
    output.write_bytes(b"cached")
    newer = video.stat().st_mtime + 5
    import os

    os.utime(output, (newer, newer))
    assert encode_motion_clip(video, output, 24) is False
    assert output.read_bytes() == b"cached"
