"""Пробные целые кадры text2img. Не трогает images/01.jpg."""

from __future__ import annotations

import os
import random
import sys
from pathlib import Path

from dotenv import load_dotenv

_SCRIPTS = Path(__file__).resolve().parent
ROOT = _SCRIPTS.parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from chain_stills import fetch_image, sample_settings, still_checkpoint  # noqa: E402
from comfyui_client import comfyui_base_url, is_comfyui_online, queue_prompt, wait_for_prompt  # noqa: E402

STYLE = (
    "dark nocturnal tropical jungle, wet stone, warm oil lantern, "
    "realistic oil painting, visible brushstrokes, deep shadows, "
    "first person view, no people, no text"
)
NEGATIVE = "people, face, text, watermark, daylight, modern objects, photograph, blurry, cartoon"

PROMPTS = {
    "01": (
        "First-person night view of an elevated pale limestone Maya sacbe road "
        "in warm jungle rain beneath broad wet palms, a small oil lantern glowing "
        "on the wet stone curb, " + STYLE
    ),
    "02": (
        "First-person night view beside a towering sacred ceiba tree with pale "
        "buttress roots framing broad dry-laid Maya limestone steps in warm lantern light, "
        "night rain, " + STYLE
    ),
}


def workflow(ckpt: str, prompt: str, steps: int, cfg: float, scheduler: str) -> dict:
    def clip(text: str) -> dict:
        return {"class_type": "CLIPTextEncode", "inputs": {"text": text, "clip": ["1", 1]}}

    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "3": clip(prompt),
        "4": clip(NEGATIVE),
        "5": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": 1376, "height": 768, "batch_size": 1},
        },
        "6": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "positive": ["3", 0],
                "negative": ["4", 0],
                "latent_image": ["5", 0],
                "seed": random.randint(1, 2_147_483_647),
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "euler",
                "scheduler": scheduler,
                "denoise": 1.0,
            },
        },
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": "maya_try"}},
    }


def main() -> int:
    load_dotenv(ROOT / ".env", override=True)
    episode = Path(sys.argv[1])
    out_dir = episode / "motion_preview" / "comfy_try"
    out_dir.mkdir(parents=True, exist_ok=True)
    comfy_root = Path(os.getenv("COMFYUI_ROOT", r"C:\Users\haqury\comfyui-amd-windows-setup\ComfyUI"))
    ckpt = still_checkpoint(comfy_root)
    steps, cfg, scheduler = sample_settings(ckpt, 0, 0.0)
    base_url = comfyui_base_url()
    if not is_comfyui_online(base_url, timeout=3):
        print(f"[ERROR] ComfyUI не запущен ({base_url})", file=sys.stderr)
        return 1
    print(f"Чекпоинт: {ckpt}, шагов {steps}, cfg {cfg}, scheduler {scheduler}", flush=True)
    for image_id, prompt in PROMPTS.items():
        dest = out_dir / f"{image_id}.jpg"
        print(f"{image_id}: рисую", flush=True)
        prompt_id = queue_prompt(base_url, workflow(ckpt, prompt, steps, cfg, scheduler))
        entry = wait_for_prompt(base_url, prompt_id, timeout_sec=3600)
        fetch_image(base_url, entry, dest)
        print(f"Сохранено: {dest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
