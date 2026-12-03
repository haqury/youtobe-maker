"""Сначала оживить отмеченные кадры в ComfyUI, затем собрать ролик 2.5D.

Готовые images/NN.mp4 сборка повторяет на длительность кадра и кладёт оверлеи поверх.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
ROOT = _SCRIPTS.parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from stdio_utf8 import configure_utf8_stdio


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="ComfyUI-анимации отмеченных кадров, затем сборка 2.5D."
    )
    parser.add_argument("episode", type=Path)
    args = parser.parse_args(argv)
    episode_dir = args.episode.expanduser().resolve()
    if not episode_dir.is_dir():
        print(f"Папка не найдена: {episode_dir}", file=sys.stderr)
        return 1

    print("Шаг 1: оживление отмеченных кадров (ComfyUI).", flush=True)
    from animate_frames import main as animate_main

    code = animate_main([str(episode_dir)])
    if code != 0:
        return code

    print("Шаг 2: сборка видео 2.5D. Готовые ролики повторяются, оверлеи поверх.", flush=True)
    from build_sleep_video import main as build_main

    return build_main([str(episode_dir)])


if __name__ == "__main__":
    raise SystemExit(main())
