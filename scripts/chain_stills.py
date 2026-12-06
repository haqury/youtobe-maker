"""Кадры 01.1, 01.2, 01.3 от целой картины.

Если у шага есть KEEP / CAMERA / ADD / WHERE, камера — это кадрирование
базового jpg, а Comfy дорисовывает только зону WHERE. Пиксели вне маски
возвращаются с кадра после камеры, поэтому койка и дверь не переписываются.

Старая строка «From 01, …» без этих полей остаётся цельным img2img.

    python scripts/chain_stills.py путь/к/эпизоду
    python scripts/chain_stills.py путь/к/эпизоду --dry-run
"""

from __future__ import annotations

import argparse
import os
import random
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_SCRIPTS = Path(__file__).resolve().parent
ROOT = _SCRIPTS.parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from comfyui_client import (  # noqa: E402
    comfyui_base_url,
    download_output_file,
    is_comfyui_online,
    queue_prompt,
    upload_image,
    wait_for_prompt,
    _iter_output_files,
)
from image_ids import normalize_image_id  # noqa: E402
from stdio_utf8 import configure_utf8_stdio  # noqa: E402

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
FROM_RE = re.compile(r"^From\s+(\d+(?:\.\d+)?)(?:\s*,\s*([\s\S]+))?$", re.IGNORECASE)
IMAGE_LINE_RE = re.compile(r"^\[IMAGE\|(\d+(?:\.\d+)?)\]\s*(.*)$", re.IGNORECASE)
FIELD_LINE_RE = re.compile(r"^(KEEP|CAMERA|ADD|WHERE):\s*(.*)$", re.IGNORECASE)
CAMERA_RE = re.compile(
    r"(pan|zoom|tilt)\s+(left|right|in|out|up|down)\s+(\d+(?:\.\d+)?)\s*%",
    re.IGNORECASE,
)
LOCK = (
    "same room, same materials, same candlelight, same camera height, "
    "same oil painting illustration, same brushwork, no people, no text"
)
PAINT_LOCK = "same oil painting illustration, same brushwork, candlelight, no text"
NEGATIVE = "people, face, text, watermark, different room, new furniture, daylight, flash"
PAINT_NEGATIVE = (
    "text, watermark, daylight, flash, close-up face, deformed anatomy, "
    "new furniture inside the lit cabin, white wall, blank canvas, empty rectangle, flat plaster"
)


@dataclass(frozen=True)
class PlateStep:
    image_id: str
    parent_id: str
    prompt: str
    keep: str = ""
    camera: str = ""
    add: str = ""
    where: str = ""

    @property
    def has_fields(self) -> bool:
        return bool(self.keep or self.camera or self.add or self.where)

    def needs_paint(self) -> bool:
        return self.add.strip().lower() not in ("", "none")


def parent_of(image_id: str, prompt: str) -> str:
    found = FROM_RE.match(prompt.strip())
    if found:
        return normalize_image_id(found.group(1))
    whole, _, frac = image_id.partition(".")
    if not frac:
        return ""
    step = int(frac)
    if step <= 1:
        return whole
    return f"{whole}.{step - 1}"


def read_plate_steps(text: str) -> list[PlateStep]:
    """Первое описание каждого дробного кадра, вместе с KEEP/CAMERA/ADD/WHERE."""
    seen: set[str] = set()
    rows: list[PlateStep] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = IMAGE_LINE_RE.match(lines[index].strip())
        index += 1
        if not match:
            continue
        image_id = normalize_image_id(match.group(1))
        if "." not in image_id or image_id in seen:
            continue
        rest = match.group(2).strip()
        fields = {"keep": "", "camera": "", "add": "", "where": ""}
        while index < len(lines):
            field = FIELD_LINE_RE.match(lines[index].strip())
            if not field:
                break
            fields[field.group(1).lower()] = field.group(2).strip()
            index += 1
        seen.add(image_id)
        rows.append(
            PlateStep(
                image_id=image_id,
                parent_id=parent_of(image_id, rest),
                prompt=rest,
                keep=fields["keep"],
                camera=fields["camera"],
                add=fields["add"],
                where=fields["where"],
            )
        )
    return rows


def apply_camera(image, camera: str):
    """Сдвиг и увеличение внутри той же картины. Пустую полосу за краем не рисуем."""
    pan, zoom, tilt = camera_offsets(camera)
    return view_at(image, pan, zoom, tilt)


def camera_offsets(camera: str) -> tuple[float, float, float]:
    """pan влево, zoom ближе, tilt вверх. Доли кадра, от 0 до 1."""
    text = (camera or "").strip().lower()
    if text in ("", "none"):
        return 0.0, 0.0, 0.0
    found = CAMERA_RE.search(text)
    if not found:
        return 0.0, 0.0, 0.0
    kind, direction, amount = found.group(1).lower(), found.group(2).lower(), float(found.group(3)) / 100.0
    pan = zoom = tilt = 0.0
    if kind == "pan":
        pan = amount if direction == "left" else -amount
    elif kind == "zoom":
        zoom = amount if direction == "in" else -amount
    elif kind == "tilt":
        tilt = amount if direction == "up" else -amount
    return pan, zoom, tilt


def view_at(base, pan_left: float = 0.0, zoom_in: float = 0.0, tilt_up: float = 0.0):
    """Окно внутри картины. Сдвиг влево укрупняет левую часть, не дорисовывая край."""
    from PIL import Image

    src = base.convert("RGB")
    width, height = src.size
    span = max(0.45, 1.0 - max(abs(pan_left), abs(tilt_up)))
    scale = max(0.5, 1.0 + zoom_in, 1.0 / span)
    crop_w = max(1, min(width, int(round(width / scale))))
    crop_h = max(1, min(height, int(round(height / scale))))
    center_x = width / 2 - pan_left * width
    center_y = height / 2 - tilt_up * height
    left = int(round(center_x - crop_w / 2))
    top = int(round(center_y - crop_h / 2))
    left = min(max(0, left), width - crop_w)
    top = min(max(0, top), height - crop_h)
    crop = src.crop((left, top, left + crop_w, top + crop_h))
    if crop.size != (width, height):
        crop = crop.resize((width, height), Image.Resampling.LANCZOS)
    return crop


def region_mask(plate, where: str):
    """Белым отмечено только место для ADD. Светлый центр каюты с краёв снимается."""
    from PIL import Image, ImageFilter

    width, height = plate.size
    box = Image.new("L", (width, height), 0)
    text = (where or "").strip().lower()
    if text in ("", "none"):
        return box
    left = "left" in text
    right = "right" in text
    lower = any(word in text for word in ("lower", "bottom", "front", "foreground", "below", "nearest the viewer"))
    upper = any(word in text for word in ("upper", "top", "overhead", "ceiling", "sky"))
    if left and right and not lower:
        box.paste(255, (0, 0, max(1, int(width * 0.18)), height))
        box.paste(255, (int(width * 0.82), 0, width, height))
    elif left and lower:
        box.paste(255, (0, int(height * 0.55), max(1, int(width * 0.28)), height))
    elif right and lower:
        box.paste(255, (int(width * 0.72), int(height * 0.55), width, height))
    elif left and upper:
        box.paste(255, (0, 0, max(1, int(width * 0.22)), int(height * 0.40)))
    elif right and upper:
        box.paste(255, (int(width * 0.72), 0, width, int(height * 0.40)))
    elif left:
        box.paste(255, (0, 0, max(1, int(width * 0.15)), height))
    elif right:
        box.paste(255, (int(width * 0.84), 0, width, height))
    elif lower and "center" in text:
        box.paste(255, (int(width * 0.30), int(height * 0.72), int(width * 0.70), height))
    elif lower:
        box.paste(255, (int(width * 0.12), int(height * 0.78), int(width * 0.88), height))
    elif upper:
        box.paste(255, (0, 0, width, max(1, int(height * 0.28))))
    elif "center" in text:
        box.paste(255, (int(width * 0.35), int(height * 0.35), int(width * 0.65), int(height * 0.65)))
    if box.getbbox() is None:
        return box
    if not (left or right):
        return box
    bright = plate.convert("L").point(lambda value: 255 if value > 70 else 0)
    protect = bright.filter(ImageFilter.MaxFilter(41))
    kept = Image.new("L", (width, height), 0)
    kept.paste(box, mask=Image.eval(protect, lambda value: 255 - value))
    if kept.getbbox() is None:
        return box
    return kept


def paint_prompt(add: str) -> str:
    return f"{add.strip()}, distant, small in the frame, {PAINT_LOCK}"


def denoise_for(prompt: str) -> float:
    text = prompt.lower()
    if any(word in text for word in ("subtle", "slightly", "shifting gaze", "tilting", "raising gaze")):
        return 0.22
    if any(word in text for word in ("closer", "steps", "leaning", "close ")):
        return 0.45
    return 0.38


def draw_prompt(prompt: str) -> str:
    found = FROM_RE.match(prompt.strip())
    body = (found.group(2) or "").strip() if found else prompt.strip()
    return f"{body}, {LOCK}"


def chain_cues(episode_dir: Path) -> list[PlateStep]:
    """Уникальные шаги в порядке сценария."""
    script = episode_dir / "script.md"
    if not script.is_file():
        return []
    return read_plate_steps(script.read_text(encoding="utf-8-sig"))


def find_still(images_dir: Path, image_id: str) -> Path | None:
    for suffix in IMAGE_SUFFIXES:
        candidate = images_dir / f"{image_id}{suffix}"
        if candidate.is_file():
            return candidate
    return None


def still_checkpoint(comfy_root: Path) -> str:
    explicit = os.getenv("COMFYUI_STILL_CKPT", "").strip()
    folder = comfy_root / "models" / "checkpoints"
    if explicit:
        if "ltx" in explicit.lower():
            raise RuntimeError(
                f"COMFYUI_STILL_CKPT={explicit} — это видео LTX. "
                "Для 01.1 нужен чекпоинт картинки (Flux или SD) в models/checkpoints."
            )
        if not (folder / explicit).is_file():
            raise RuntimeError(f"Нет чекпоинта: {folder / explicit}")
        return explicit
    if folder.is_dir():
        for path in sorted(folder.glob("*.safetensors")):
            if "ltx" not in path.name.lower():
                return path.name
    raise RuntimeError(
        "В ComfyUI нет чекпоинта картинки. Положите Flux или SD в "
        f"{folder} и задайте COMFYUI_STILL_CKPT. LTX кадры 01.1 не рисует."
    )


def img2img_workflow(
    *,
    ckpt: str,
    image_name: str,
    prompt: str,
    negative: str,
    seed: int,
    steps: int,
    cfg: float,
    denoise: float,
    scheduler: str,
) -> dict:
    def clip(text: str) -> dict:
        return {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": text, "clip": ["1", 1]},
        }

    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "3": clip(prompt),
        "4": clip(negative),
        "5": {
            "class_type": "VAEEncode",
            "inputs": {"pixels": ["2", 0], "vae": ["1", 2]},
        },
        "6": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "positive": ["3", 0],
                "negative": ["4", 0],
                "latent_image": ["5", 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "euler",
                "scheduler": scheduler,
                "denoise": denoise,
            },
        },
        "7": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["6", 0], "vae": ["1", 2]},
        },
        "8": {
            "class_type": "SaveImage",
            "inputs": {"images": ["7", 0], "filename_prefix": "chain_still"},
        },
    }


def save_jpg(source: Path, dest: Path) -> None:
    from PIL import Image

    with Image.open(source) as handle:
        frame = handle.convert("RGB")
        dest.parent.mkdir(parents=True, exist_ok=True)
        frame.save(dest, quality=92)


def sample_settings(ckpt: str, steps: int, cfg: float) -> tuple[int, float, str]:
    """Lightning обучена на 4 шага и CFG 1. Обычной модели оставляем 20 / 6."""
    if "lightning" in ckpt.lower() or "4step" in ckpt.lower():
        return (steps or 4, cfg or 1.0, "sgm_uniform")
    return (steps or 20, cfg or 6.0, "normal")


def inpaint_workflow(
    *,
    ckpt: str,
    image_name: str,
    mask_name: str,
    prompt: str,
    negative: str,
    seed: int,
    steps: int,
    cfg: float,
    scheduler: str,
) -> dict:
    def clip(text: str) -> dict:
        return {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": text, "clip": ["1", 1]},
        }

    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "3": clip(prompt),
        "4": clip(negative),
        "10": {"class_type": "LoadImage", "inputs": {"image": mask_name}},
        "9": {
            "class_type": "ImageToMask",
            "inputs": {"image": ["10", 0], "channel": "red"},
        },
        "5": {
            "class_type": "VAEEncodeForInpaint",
            "inputs": {"pixels": ["2", 0], "vae": ["1", 2], "mask": ["9", 0], "grow_mask_by": 4},
        },
        "6": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "positive": ["3", 0],
                "negative": ["4", 0],
                "latent_image": ["5", 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "euler",
                "scheduler": scheduler,
                "denoise": 1.0,
            },
        },
        "7": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["6", 0], "vae": ["1", 2]},
        },
        "8": {
            "class_type": "SaveImage",
            "inputs": {"images": ["7", 0], "filename_prefix": "chain_inpaint"},
        },
    }


def fetch_image(base_url: str, entry: dict, dest: Path) -> None:
    files = _iter_output_files(entry.get("outputs") or {})
    images = [item for item in files if item["filename"].lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
    if not images:
        raise RuntimeError("ComfyUI не вернул картинку")
    temp = dest.with_suffix(".download.png")
    download_output_file(base_url, images[-1], temp)
    save_jpg(temp, dest)
    temp.unlink(missing_ok=True)


def generate_one(
    base_url: str,
    parent: Path,
    dest: Path,
    *,
    ckpt: str,
    prompt: str,
    denoise: float,
    steps: int,
    cfg: float,
    scheduler: str,
) -> None:
    uploaded = upload_image(base_url, parent)
    workflow = img2img_workflow(
        ckpt=ckpt,
        image_name=uploaded,
        prompt=prompt,
        negative=NEGATIVE,
        seed=random.randint(1, 2_147_483_647),
        steps=steps,
        cfg=cfg,
        denoise=denoise,
        scheduler=scheduler,
    )
    prompt_id = queue_prompt(base_url, workflow)
    entry = wait_for_prompt(base_url, prompt_id, timeout_sec=3600)
    fetch_image(base_url, entry, dest)


def _drop_padded_edge(mask, camera: str):
    """Не красить полосу, которой не было на исходной картине: там модель ставит белый лист."""
    pan, _zoom, tilt = camera_offsets(camera)
    width, height = mask.size
    trimmed = mask.copy()
    if pan > 0.005:
        trimmed.paste(0, (0, 0, max(1, int(width * pan)), height))
    elif pan < -0.005:
        cut = max(1, int(width * -pan))
        trimmed.paste(0, (width - cut, 0, width, height))
    if tilt > 0.005:
        trimmed.paste(0, (0, 0, width, max(1, int(height * tilt))))
    elif tilt < -0.005:
        cut = max(1, int(height * -tilt))
        trimmed.paste(0, (0, height - cut, width, height))
    return trimmed


def _washed_out(plate, painted, mask) -> bool:
    import numpy as np

    area = np.asarray(mask) > 128
    if int(area.sum()) < 20:
        return False
    before = np.asarray(plate, dtype=np.float32)[area].mean()
    after = np.asarray(painted, dtype=np.float32)[area].mean()
    return float(after - before) > 28.0


def _doorway_diff(plate, result) -> float:
    import numpy as np

    width, height = plate.size
    left, right = int(width * 0.46), int(width * 0.74)
    top, bottom = int(height * 0.18), int(height * 0.78)
    before = np.asarray(plate.crop((left, top, right, bottom)), dtype=np.float32)
    after = np.asarray(result.crop((left, top, right, bottom)), dtype=np.float32)
    return float(np.abs(before - after).max())


def render_locked(
    base_url: str,
    parent: Path,
    dest: Path,
    step: PlateStep,
    *,
    ckpt: str,
    steps: int,
    cfg: float,
    scheduler: str,
) -> None:
    from PIL import Image, ImageFilter

    with Image.open(parent) as handle:
        plate = apply_camera(handle, step.camera)
    if not step.needs_paint():
        dest.parent.mkdir(parents=True, exist_ok=True)
        plate.save(dest, quality=92)
        print(f"{step.image_id}: только камера, Comfy не вызывался")
        return
    mask = _drop_padded_edge(region_mask(plate, step.where), step.camera)
    white = sum(1 for value in mask.getdata() if value > 0)
    if white == 0:
        dest.parent.mkdir(parents=True, exist_ok=True)
        plate.save(dest, quality=92)
        print(f"{step.image_id}: зона у края кадра, оставляю картину без дорисовки")
        return
    work = dest.parent / "_chain_work"
    work.mkdir(parents=True, exist_ok=True)
    plate_path = work / f"{step.image_id}_plate.png"
    mask_path = work / f"{step.image_id}_mask.png"
    raw_path = work / f"{step.image_id}_raw.png"
    plate.save(plate_path)
    mask.convert("RGB").save(mask_path)
    uploaded = upload_image(base_url, plate_path)
    uploaded_mask = upload_image(base_url, mask_path)
    workflow = inpaint_workflow(
        ckpt=ckpt,
        image_name=uploaded,
        mask_name=uploaded_mask,
        prompt=paint_prompt(step.add),
        negative=PAINT_NEGATIVE,
        seed=random.randint(1, 2_147_483_647),
        steps=steps,
        cfg=cfg,
        scheduler=scheduler,
    )
    prompt_id = queue_prompt(base_url, workflow)
    entry = wait_for_prompt(base_url, prompt_id, timeout_sec=3600)
    fetch_image(base_url, entry, raw_path)
    with Image.open(raw_path) as painted_handle:
        painted = painted_handle.convert("RGB").resize(plate.size, Image.Resampling.LANCZOS)
    # Мягкий край только у маски. Проём каюты остаётся кадром после камеры.
    if _washed_out(plate, painted, mask):
        dest.parent.mkdir(parents=True, exist_ok=True)
        plate.save(dest, quality=92)
        print(f"{step.image_id}: дорисовка залила край светлым, оставляю картину")
        return
    feather = mask.filter(ImageFilter.GaussianBlur(6))
    merged = plate.copy()
    merged.paste(painted, mask=feather)
    dest.parent.mkdir(parents=True, exist_ok=True)
    merged.save(dest, quality=92)
    print(
        f"{step.image_id}: маска {white / (plate.size[0] * plate.size[1]):.1%}, "
        f"дверной проём max diff {_doorway_diff(plate, merged):.1f}"
    )


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    load_dotenv(ROOT / ".env", override=True)
    parser = argparse.ArgumentParser(description="Нарисовать шаги 01.1, 01.2, 01.3 через ComfyUI")
    parser.add_argument("episode", type=Path)
    parser.add_argument("--steps", type=int, default=0, help="0 = само: 4 для Lightning, иначе 20")
    parser.add_argument("--cfg", type=float, default=0.0, help="0 = само: 1 для Lightning, иначе 6")
    parser.add_argument("--only", default="", help="Один номер, например 01.1")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    episode = args.episode.expanduser().resolve()
    images_dir = episode / "images"
    if not images_dir.is_dir():
        print(f"Нет папки: {images_dir}", file=sys.stderr)
        return 1
    cues = chain_cues(episode)
    if args.only.strip():
        wanted = normalize_image_id(args.only.strip())
        cues = [step for step in cues if step.image_id == wanted]
    if not cues:
        print("В сценарии нет шагов вида [IMAGE|01.1].")
        return 0
    comfy_root = Path(os.getenv("COMFYUI_ROOT", r"C:\Users\haqury\comfyui-amd-windows-setup\ComfyUI"))
    ckpt = ""
    needs_comfy = any(not step.has_fields or step.needs_paint() for step in cues)
    if not args.dry_run and needs_comfy:
        try:
            ckpt = still_checkpoint(comfy_root)
        except RuntimeError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
        base_url = comfyui_base_url()
        if not is_comfyui_online(base_url, timeout=3):
            print(f"[ERROR] ComfyUI не запущен ({base_url}).", file=sys.stderr)
            return 1
        steps, cfg, scheduler = sample_settings(ckpt, args.steps, args.cfg)
        print(f"Чекпоинт: {ckpt}, шагов {steps}, cfg {cfg}, scheduler {scheduler}")
    else:
        base_url = ""
        steps, cfg, scheduler = 0, 0.0, ""
    written = 0
    planned_ids = {step.image_id for step in cues}
    for step in cues:
        dest = images_dir / f"{step.image_id}.jpg"
        if dest.is_file():
            print(f"{step.image_id}: уже есть {dest.name}")
            continue
        parent = find_still(images_dir, step.parent_id)
        if parent is None and step.parent_id not in planned_ids:
            print(f"[ERROR] {step.image_id}: нет родителя {step.parent_id}", file=sys.stderr)
            return 1
        if args.dry_run:
            source = parent.name if parent else f"{step.parent_id}.jpg"
            if step.has_fields:
                paint = step.add if step.needs_paint() else "none"
                print(f"{step.image_id}: от {source}, camera {step.camera or 'none'}, add {paint}")
            else:
                print(f"{step.image_id}: от {source}, denoise {denoise_for(step.prompt):.2f}")
            continue
        if parent is None:
            parent = images_dir / f"{step.parent_id}.jpg"
        if not parent.is_file():
            print(f"[ERROR] {step.image_id}: нет родителя {step.parent_id}", file=sys.stderr)
            return 1
        try:
            if step.has_fields:
                print(
                    f"{step.image_id}: от {parent.name}, camera {step.camera or 'none'}",
                    flush=True,
                )
                render_locked(
                    base_url,
                    parent,
                    dest,
                    step,
                    ckpt=ckpt,
                    steps=steps,
                    cfg=cfg,
                    scheduler=scheduler,
                )
            else:
                text = draw_prompt(step.prompt)
                strength = denoise_for(step.prompt)
                print(f"{step.image_id}: рисую от {parent.name}, denoise {strength:.2f}", flush=True)
                generate_one(
                    base_url,
                    parent,
                    dest,
                    ckpt=ckpt,
                    prompt=text,
                    denoise=strength,
                    steps=steps,
                    cfg=cfg,
                    scheduler=scheduler,
                )
        except Exception as exc:
            print(f"[ERROR] {step.image_id}: {exc}", file=sys.stderr)
            return 1
        written += 1
        print(f"Сохранено: {dest}")
    if not args.dry_run:
        print(f"Новых кадров: {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
