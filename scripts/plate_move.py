"""Плавный проезд камеры между 01 и 01.1, 01.2, 01.3.

Каждый кадр — та же базовая картина, окно сдвигается. Новые предметы
проявляются только в своей маске. На целый следующий кадр — растворение.

    python scripts/plate_move.py путь/к/эпизоду
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
ROOT = _SCRIPTS.parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from chain_stills import camera_offsets, chain_cues, find_still, region_mask, view_at  # noqa: E402
from stdio_utf8 import configure_utf8_stdio  # noqa: E402

MOVE_SEC = 4.0
HOLD_SEC = 1.2
WHOLE_FADE_SEC = 1.5
FPS = 24
OUT_W = 1280
OUT_H = 720


def smooth(amount: float) -> float:
    amount = min(1.0, max(0.0, amount))
    return amount * amount * (3.0 - 2.0 * amount)


def blend_zone(plate, dest, mask, alpha: float):
    if alpha <= 0 or mask is None:
        return plate
    strength = min(1.0, alpha)
    faded = mask.point(lambda value: int(value * strength))
    merged = plate.copy()
    merged.paste(dest, mask=faded)
    return merged


def fit_frame(image):
    from PIL import Image

    return image.convert("RGB").resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)


def _load_rgb(path: Path, size: tuple[int, int]):
    from PIL import Image

    with Image.open(path) as handle:
        frame = handle.convert("RGB")
        if frame.size != size:
            frame = frame.resize(size, Image.Resampling.LANCZOS)
        return frame


def _chains(episode: Path) -> list[tuple[str, list]]:
    groups: dict[str, list] = {}
    order: list[str] = []
    for step in chain_cues(episode):
        if not step.has_fields:
            continue
        if step.parent_id not in groups:
            groups[step.parent_id] = []
            order.append(step.parent_id)
        groups[step.parent_id].append(step)
    return [(parent_id, groups[parent_id]) for parent_id in order]


def write_move(episode: Path, out: Path) -> None:
    import imageio_ffmpeg
    from PIL import Image

    images = episode / "images"
    ready: list[tuple] = []
    for parent_id, steps in _chains(episode):
        base_path = find_still(images, parent_id)
        missing = [step.image_id for step in steps if find_still(images, step.image_id) is None]
        if base_path is None or missing:
            absent = ", ".join(missing) if missing else parent_id
            print(f"Пропуск {parent_id}: нет {absent}")
            continue
        ready.append((parent_id, base_path, steps))
    if not ready:
        raise SystemExit("Нет готовой цепочки. Сначала нарисуйте шаги 01.1, 01.2, 01.3.")

    with Image.open(ready[0][1]) as handle:
        size = handle.convert("RGB").size
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.Popen(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS),
            "-i", "-",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(out),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None

    def emit(image) -> None:
        proc.stdin.write(fit_frame(image).tobytes())

    def hold(image, seconds: float) -> None:
        for _ in range(int(round(seconds * FPS))):
            emit(image)

    def fade_to(last, nxt_image) -> None:
        whole = fit_frame(nxt_image)
        frames = max(2, int(round(WHOLE_FADE_SEC * FPS)))
        for tick in range(frames):
            emit(Image.blend(fit_frame(last), whole, tick / (frames - 1)))
        hold(nxt_image, HOLD_SEC)

    for parent_id, base_path, steps in ready:
        base = _load_rgb(base_path, size)
        keys: list[dict] = [{"pan": 0.0, "zoom": 0.0, "tilt": 0.0, "image": base, "mask": None}]
        for step in steps:
            pan, zoom, tilt = camera_offsets(step.camera)
            dest = _load_rgb(find_still(images, step.image_id), size)
            arrived = view_at(base, pan, zoom, tilt)
            mask = region_mask(arrived, step.where) if step.needs_paint() else None
            keys.append({"pan": pan, "zoom": zoom, "tilt": tilt, "image": dest, "mask": mask})
        print(f"Проезд {parent_id}: {len(steps)} шагов", flush=True)
        hold(base, HOLD_SEC)
        for index in range(1, len(keys)):
            prev, nxt = keys[index - 1], keys[index]
            frames = max(2, int(round(MOVE_SEC * FPS)))
            for tick in range(frames):
                if tick == frames - 1:
                    emit(nxt["image"])
                    continue
                amount = smooth(tick / (frames - 1))
                plate = view_at(
                    base,
                    prev["pan"] + (nxt["pan"] - prev["pan"]) * amount,
                    prev["zoom"] + (nxt["zoom"] - prev["zoom"]) * amount,
                    prev["tilt"] + (nxt["tilt"] - prev["tilt"]) * amount,
                )
                plate = blend_zone(plate, prev["image"], prev["mask"], 1.0 - amount)
                emit(blend_zone(plate, nxt["image"], nxt["mask"], amount))
            hold(nxt["image"], HOLD_SEC)
        nxt_whole = find_still(images, f"{int(parent_id) + 1:02d}")
        if nxt_whole is not None:
            fade_to(keys[-1]["image"], _load_rgb(nxt_whole, size))
    proc.stdin.close()
    code = proc.wait()
    if code != 0:
        raise SystemExit(f"ffmpeg завершился с кодом {code}")
    print(f"Проезд: {out}")


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Плавный проезд между шагами одной картины")
    parser.add_argument("episode", type=Path)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    episode = args.episode.expanduser().resolve()
    out = args.out or (episode / "motion_preview" / "plate_moves.mp4")
    write_move(episode, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
