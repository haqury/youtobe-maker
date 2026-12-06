"""Короткий цикл: едет только яркий цветной газ, остальное копируется из стила.

ComfyUI не используется. На другом ПК достаточно этого файла, папки images/
и пакетов numpy, scipy, pillow, imageio, imageio-ffmpeg.

Пример:
    python scripts/drift_still.py channels/<канал>/playlists/<плейлист>/episodes/<эпизод>

Готовые ролики ложатся в images/01.mp4 рядом с 01.jpg. Сборщик длинного видео
подхватывает их сам и крутит на весь хронометраж.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import binary_closing, binary_dilation, gaussian_filter, map_coordinates, uniform_filter

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
MIN_GAS = 0.04
MAX_GAS = 0.40


def load_plate(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB")).astype(np.float32)


def gas_structure(plate: np.ndarray) -> tuple[np.ndarray, np.ndarray, float, int]:
    """Маска конструкции (True = пиксель исходника) и заливка для сдвига газа."""
    height, width = plate.shape[:2]
    yy = np.arange(height)[:, None]
    luma = plate.mean(axis=2)
    chroma = plate.max(axis=2) - plate.min(axis=2)
    red, green, blue = plate[:, :, 0], plate[:, :, 1], plate[:, :, 2]
    gradient = np.abs(np.diff(luma, axis=0, prepend=luma[:1]))
    rail_from = int(height * 0.50)
    rail_to = int(height * 0.82)
    rail_y = rail_from + int(np.argmax(gradient[rail_from:rail_to].mean(axis=1)))
    local = uniform_filter(luma, size=17)
    ridge = binary_dilation((local - luma > 6) & (luma < 48) & (yy < rail_y), iterations=2)
    amber = (red > blue + 20) & (red > green)
    gas = (luma > 58) & (chroma > 34) & (yy < rail_y - 6) & (~ridge) & (~amber)
    gas = binary_closing(gas, iterations=2)
    alpha = gaussian_filter(gas.astype(np.float32), 0.8)
    alpha[ridge | (yy >= rail_y - 2)] = 0
    structure = (alpha < 0.08) | ridge | (yy >= rail_y - 2)
    soft = np.stack([gaussian_filter(plate[:, :, channel], 10) for channel in range(3)], axis=2)
    fill = np.where(structure[..., None], soft, plate)
    return structure, fill, float((~structure).mean()), rail_y


def paint_drift(
    plate: np.ndarray,
    structure: np.ndarray,
    fill: np.ndarray,
    phase: float,
    amp_x: float = 12.0,
    amp_y: float = 6.0,
) -> np.ndarray:
    """Один кадр цикла. Пиксели structure совпадают с plate."""
    height, width = plate.shape[:2]
    yy, xx = np.mgrid[0:height, 0:width]
    shift_x = np.sin(phase + yy / 110.0) * amp_x + np.sin(phase * 2) * 3
    shift_y = np.cos(phase + xx / 280.0) * amp_y
    ys = np.clip(yy + shift_y, 0, height - 1)
    xs = np.clip(xx + shift_x, 0, width - 1)
    warped = np.empty_like(plate)
    for channel in range(3):
        warped[:, :, channel] = map_coordinates(fill[:, :, channel], [ys, xs], order=1, mode="nearest")
    warped[structure] = plate[structure]
    return np.clip(warped, 0, 255).astype(np.uint8)


def render_loop(
    plate: np.ndarray,
    *,
    frames: int = 48,
    amp_x: float = 12.0,
    amp_y: float = 6.0,
) -> tuple[list[np.ndarray], float] | None:
    structure, fill, gas_ratio, _rail_y = gas_structure(plate)
    if gas_ratio < MIN_GAS or gas_ratio > MAX_GAS:
        return None
    count = max(8, int(frames))
    loop = [
        paint_drift(plate, structure, fill, 2 * np.pi * index / count, amp_x, amp_y)
        for index in range(count)
    ]
    return loop, gas_ratio


def list_stills(images_dir: Path, only: set[str] | None) -> list[Path]:
    found: list[Path] = []
    for path in sorted(images_dir.iterdir()):
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        if not path.stem.isdigit():
            continue
        if only and path.stem not in only:
            continue
        found.append(path)
    return found


def write_clip(frames: list[np.ndarray], dest: Path, fps: int) -> None:
    import imageio.v3 as iio

    dest.parent.mkdir(parents=True, exist_ok=True)
    iio.imwrite(dest, frames, fps=fps, codec="libx264", pixelformat="yuv420p")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сдвиг газа на стилах эпизода, без ComfyUI")
    parser.add_argument("episode", type=Path)
    parser.add_argument("--only", default="", help="Стемы через запятую, например 03,04,06")
    parser.add_argument("--frames", type=int, default=48, help="Кадров в цикле. 48 при 12 fps = 4 с")
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--amp-x", type=float, default=12.0)
    parser.add_argument("--amp-y", type=float, default=6.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    episode = args.episode.expanduser().resolve()
    images_dir = episode / "images"
    if not images_dir.is_dir():
        print(f"Нет папки: {images_dir}", file=sys.stderr)
        return 1
    only = {part.strip().zfill(2) for part in args.only.split(",") if part.strip()} or None
    stills = list_stills(images_dir, only)
    if not stills:
        print(f"В {images_dir} нет пронумерованных стилов.", file=sys.stderr)
        return 1
    written = 0
    for path in stills:
        plate = load_plate(path)
        _structure, _fill, gas_ratio, rail_y = gas_structure(plate)
        if gas_ratio < MIN_GAS or gas_ratio > MAX_GAS:
            print(f"{path.name}: пропуск, газ {gas_ratio:.1%} (нужно {MIN_GAS:.0%}–{MAX_GAS:.0%}), перила y={rail_y}")
            continue
        if args.dry_run:
            print(f"{path.name}: газ {gas_ratio:.1%}, перила y={rail_y}")
            continue
        rendered = render_loop(plate, frames=args.frames, amp_x=args.amp_x, amp_y=args.amp_y)
        if rendered is None:
            print(f"{path.name}: пропуск")
            continue
        frames, ratio = rendered
        dest = images_dir / f"{path.stem}.mp4"
        write_clip(frames, dest, args.fps)
        written += 1
        print(f"{path.name}: {dest.name}, газ {ratio:.1%}, {len(frames)} кадров, {len(frames) / args.fps:.1f} с")
    if not args.dry_run:
        print(f"Готово клипов: {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
