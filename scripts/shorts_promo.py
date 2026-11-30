"""Вертикальный промо-Short эпизода: 1080x1920, голос эпизода, его кадры и тихий фон.

Длинную сборку final_video не трогает. Результат: <эпизод>/short_promo.mp4.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from channel_settings import channel_root_from_episode, playlist_dir_from_episode
from intro_brand import _filter_path, find_font, find_serif_font

WIDTH = 1080
HEIGHT = 1920
FPS = 30
SHORT_NAME = "short_promo.mp4"
DEFAULTS_NAME = "shorts_defaults.json"
OUTRO_FILE_NAME = "shorts_outro.mp3"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
GAP_SEC = 0.4
VISUAL_KEYS = (
    "slide_sec",
    "crossfade_sec",
    "font_size",
    "target_font_size",
    "subtitle_y_ratio",
    "ambient_volume",
)

BUILTIN_DEFAULTS: dict[str, object] = {
    "default_atmosphere_text": "Imagine you're lying in bed, letting the whole day fade away.",
    "default_target_phrase": "La noche es tranquila.",
    "default_native_translation": "The night is peaceful.",
    "outro_voice_text": (
        "You are learning a language in your sleep, one quiet phrase at a time. "
        "The full three-hour episode is on this channel. Subscribe, and let the night keep teaching you."
    ),
    "slide_sec": 2.5,
    "crossfade_sec": 0.6,
    "font_size": 52,
    "target_font_size": 72,
    "subtitle_y_ratio": 0.56,
    "ambient_volume": 0.1,
}


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    kind: str
    text: str
    caption: str = ""


def builtin_defaults() -> dict[str, object]:
    return dict(BUILTIN_DEFAULTS)


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def load_defaults_file(folder: Path) -> dict[str, object]:
    raw = _read_json(folder / DEFAULTS_NAME)
    if not raw:
        return {}
    kept: dict[str, object] = {}
    for key in BUILTIN_DEFAULTS:
        if key in raw and raw[key] not in ("", None):
            kept[key] = raw[key]
    return kept


def shown_defaults(folder: Path) -> dict[str, object]:
    """Форма плейлиста: только его файл поверх встроенных текстов."""
    return merge_defaults(builtin_defaults(), load_defaults_file(folder))


def save_defaults_file(folder: Path, data: dict[str, object]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / DEFAULTS_NAME
    path.write_text(
        json.dumps(normalize_defaults(data), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def normalize_defaults(raw: dict | None) -> dict[str, object]:
    source = raw if isinstance(raw, dict) else {}
    out = builtin_defaults()
    for key in (
        "default_atmosphere_text",
        "default_target_phrase",
        "default_native_translation",
        "outro_voice_text",
    ):
        if key in source:
            out[key] = str(source.get(key) or "").strip()
    out["slide_sec"] = _clamp(source.get("slide_sec", out["slide_sec"]), 0.0, 8.0, 2.5)
    out["crossfade_sec"] = _clamp(source.get("crossfade_sec", out["crossfade_sec"]), 0.15, 1.5, 0.6)
    out["font_size"] = int(_clamp(source.get("font_size", out["font_size"]), 28, 84, 52))
    out["target_font_size"] = int(_clamp(source.get("target_font_size", out["target_font_size"]), 36, 110, 72))
    out["subtitle_y_ratio"] = _clamp(source.get("subtitle_y_ratio", out["subtitle_y_ratio"]), 0.34, 0.68, 0.56)
    out["ambient_volume"] = _clamp(source.get("ambient_volume", out["ambient_volume"]), 0.02, 0.3, 0.1)
    return out


def _clamp(value: object, low: float, high: float, default: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return min(high, max(low, number))


def merge_defaults(base: dict[str, object], overlay: dict[str, object]) -> dict[str, object]:
    merged = dict(base)
    for key, value in overlay.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip() and key in merged:
            continue
        merged[key] = value
    return normalize_defaults(merged)


def resolve_defaults(episode_dir: Path) -> dict[str, object]:
    merged = builtin_defaults()
    playlist_dir = playlist_dir_from_episode(episode_dir)
    if playlist_dir is not None:
        merged = merge_defaults(merged, load_defaults_file(playlist_dir))
    return merged


def snapshot_from_defaults(defaults: dict[str, object]) -> dict[str, object]:
    return {
        "atmosphere_text": defaults["default_atmosphere_text"],
        "target_phrase": defaults["default_target_phrase"],
        "native_translation": defaults["default_native_translation"],
        "use_playlist_outro": True,
        "outro_voice_text": "",
        "slide_sec": defaults["slide_sec"],
        "crossfade_sec": defaults["crossfade_sec"],
        "font_size": defaults["font_size"],
        "target_font_size": defaults["target_font_size"],
        "subtitle_y_ratio": defaults["subtitle_y_ratio"],
        "ambient_volume": defaults["ambient_volume"],
        "output": SHORT_NAME,
    }


def seed_episode_shorts(episode_dir: Path) -> None:
    """Снимок текстов плейлиста в новый эпизод. Уже заполненный текст не затирает."""
    path = episode_dir / "episode_config.json"
    data = _read_json(path)
    shorts = data.get("shorts") if isinstance(data.get("shorts"), dict) else {}
    if str(shorts.get("atmosphere_text") or "").strip():
        return
    data["shorts"] = snapshot_from_defaults(resolve_defaults(episode_dir))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_episode_shorts(episode_dir: Path) -> dict[str, object]:
    data = _read_json(episode_dir / "episode_config.json")
    shorts = data.get("shorts") if isinstance(data.get("shorts"), dict) else {}
    return shorts


def save_episode_shorts(episode_dir: Path, shorts: dict[str, object]) -> None:
    from studio_ai import load_episode_config, save_episode_config

    channel_dir = channel_root_from_episode(episode_dir)
    cfg = load_episode_config(episode_dir, channel_dir.name, channel_dir)
    current = cfg.get("shorts") if isinstance(cfg.get("shorts"), dict) else {}
    current.update(shorts)
    current["output"] = SHORT_NAME
    cfg["shorts"] = current
    save_episode_config(episode_dir, cfg)


def render_inputs(episode_dir: Path) -> tuple[dict[str, object], dict[str, object]]:
    """Визуальные настройки и тексты, которые пойдут в ролик."""
    defaults = resolve_defaults(episode_dir)
    saved = load_episode_shorts(episode_dir)
    visual = dict(defaults)
    for key in VISUAL_KEYS:
        if key in saved and saved.get(key) not in ("", None):
            visual[key] = saved[key]
    visual = normalize_defaults(
        {
            **defaults,
            **{key: visual[key] for key in VISUAL_KEYS},
        }
    )
    use_default_outro = bool(saved.get("use_playlist_outro", True))
    outro_text = str(defaults["outro_voice_text"] or "").strip()
    if not use_default_outro:
        outro_text = str(saved.get("outro_voice_text") or "").strip() or outro_text
    texts = {
        "atmosphere_text": str(saved.get("atmosphere_text") or defaults["default_atmosphere_text"]).strip(),
        "target_phrase": str(saved.get("target_phrase") or defaults["default_target_phrase"]).strip(),
        "native_translation": str(saved.get("native_translation") or defaults["default_native_translation"]).strip(),
        "use_playlist_outro": use_default_outro,
        "outro_voice_text": outro_text,
    }
    return visual, texts


def outro_audio_file(episode_dir: Path, use_playlist: bool) -> Path | None:
    if not use_playlist:
        return None
    playlist_dir = playlist_dir_from_episode(episode_dir)
    if playlist_dir is None:
        return None
    path = playlist_dir / OUTRO_FILE_NAME
    if path.is_file() and path.stat().st_size > 0:
        return path
    return None


def list_episode_images(episode_dir: Path) -> list[Path]:
    folder = episode_dir / "images"
    if not folder.is_dir():
        return []
    return sorted(
        (path for path in folder.iterdir() if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES),
        key=lambda path: path.name.lower(),
    )


def wrap_lines(text: str, width: int) -> list[str]:
    words = text.replace("\n", " ").split()
    if not words:
        return []
    limit = max(8, width)
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else f"{current} {word}"
        if len(trial) > limit and current:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    return lines[:5]


def slide_durations(count: int, audio_sec: float, slide_sec: float, crossfade_sec: float) -> tuple[list[float], float]:
    """Длительности слайдов и фактический crossfade так, чтобы сумма сошлась с аудио."""
    if count <= 0 or audio_sec <= 0.3:
        raise RuntimeError("Для Short нужны картинки и непустая озвучка.")
    if count == 1:
        return [audio_sec], 0.0
    crossfade = min(float(crossfade_sec), audio_sec / count * 0.45, 1.2)
    crossfade = max(0.12, crossfade)
    even = (audio_sec + (count - 1) * crossfade) / count
    preferred = float(slide_sec)
    if preferred <= 0 or preferred >= even - 0.05:
        return [even] * count, crossfade
    hold = max(preferred, crossfade + 0.2)
    last = audio_sec - (count - 1) * (hold - crossfade)
    if last < hold:
        return [even] * count, crossfade
    return [hold] * (count - 1) + [last], crossfade


def subtitle_origin(line_count: int, font_size: int, y_ratio: float) -> int:
    line_h = int(font_size * 1.28)
    block = max(1, line_count) * line_h
    center = int(HEIGHT * y_ratio)
    top = center - block // 2
    floor = 240
    ceiling = HEIGHT - 420 - block
    return max(floor, min(top, ceiling))


def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(args: list[str]) -> None:
    import subprocess

    proc = subprocess.run(
        [_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "ffmpeg")[-900:])


def _probe(path: Path) -> float:
    from ambient_tail import probe_duration

    duration = probe_duration(path)
    if duration <= 0:
        raise RuntimeError(f"Не удалось прочитать длительность {path.name}")
    return duration


def _font() -> Path:
    try:
        return find_serif_font()
    except RuntimeError:
        return find_font(("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"))


async def _speak(episode_dir: Path, chunk_id: str, role: str, text: str, dest: Path | None = None) -> Path:
    from isekai_config import load_isekai_settings, speech_pitch, speech_speed_bias
    from isekai_voice import Line, _synthesize, cache_name, effective_tts_speed, rate_for_speed, voice_setting_key

    settings = load_isekai_settings(episode_dir)
    voice_key = voice_setting_key(role)
    voice = settings.get(voice_key, "").strip()
    if not voice:
        raise RuntimeError(f"В channel_config.md нет голоса {voice_key} для Short.")
    bias = speech_speed_bias(settings)
    pitch = speech_pitch(settings)
    speed = 0.9
    line = Line(chunk_id, role, speed, text)
    if dest is None:
        cache = episode_dir / "audio_cache"
        cache.mkdir(parents=True, exist_ok=True)
        dest = cache / cache_name(line.chunk_id, line.role, voice, line.speed, line.text, bias=bias, pitch=pitch)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    tts_speed = effective_tts_speed(line.speed, bias)
    print(f"Short TTS {role}: {text[:70]}", flush=True)
    await _synthesize(text, voice, rate_for_speed(tts_speed), dest, pitch=pitch)
    return dest


def _outro_cache(folder: Path, text: str, episode_dir: Path) -> Path:
    from isekai_config import load_isekai_settings, speech_pitch, speech_speed_bias

    settings = load_isekai_settings(episode_dir)
    voice = settings.get("MENTOR_NATIVE", "")
    token = f"{voice}|{speech_speed_bias(settings)}|{speech_pitch(settings)}|{text}"
    digest = hashlib.md5(token.encode("utf-8")).hexdigest()[:16]
    return folder / "shorts_cache" / f"outro_{digest}.mp3"


async def build_voice(episode_dir: Path, texts: dict[str, object]) -> tuple[Path, list[Cue]]:
    from isekai_voice import ensure_silence

    atmosphere = str(texts["atmosphere_text"])
    phrase = str(texts["target_phrase"])
    translation = str(texts["native_translation"])
    outro_text = str(texts["outro_voice_text"])
    for label, value in (
        ("описание атмосферы", atmosphere),
        ("фраза", phrase),
        ("перевод", translation),
        ("аутро", outro_text),
    ):
        if not value:
            raise RuntimeError(f"Пустой текст Short: {label}.")

    native_1 = await _speak(episode_dir, "short_atmo", "MENTOR_NATIVE", atmosphere)
    target = await _speak(episode_dir, "short_phrase", "MENTOR_TARGET", phrase)
    native_2 = await _speak(episode_dir, "short_trans", "MENTOR_NATIVE", translation)
    ready_outro = outro_audio_file(episode_dir, bool(texts["use_playlist_outro"]))
    if ready_outro is not None:
        outro = ready_outro
        print(f"Short аутро: готовый файл {outro.name}", flush=True)
    else:
        folder = playlist_dir_from_episode(episode_dir) or channel_root_from_episode(episode_dir)
        outro = _outro_cache(folder, outro_text, episode_dir)
        await _speak(episode_dir, "short_outro", "MENTOR_NATIVE", outro_text, dest=outro)

    cache = episode_dir / ".video_cache"
    cache.mkdir(parents=True, exist_ok=True)
    gap = ensure_silence(cache, GAP_SEC)
    parts = [native_1, gap, target, gap, native_2, gap, outro]
    voice = cache / "short_voice.m4a"
    _concat_audio(parts, voice)

    clock = 0.0
    cues: list[Cue] = []
    for path, kind, text, caption in (
        (native_1, "native", atmosphere, ""),
        (target, "target", phrase, translation),
        (native_2, "native", translation, ""),
        (outro, "outro", outro_text, ""),
    ):
        dur = _probe(path)
        cues.append(Cue(clock, clock + dur, kind, text, caption))
        clock += dur + GAP_SEC
    return voice, cues


def _concat_audio(parts: list[Path], dest: Path) -> None:
    args: list[str] = []
    filters: list[str] = []
    for index, path in enumerate(parts):
        args += ["-i", str(path)]
        filters.append(f"[{index}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a{index}]")
    joined = "".join(f"[a{index}]" for index in range(len(parts)))
    filters.append(f"{joined}concat=n={len(parts)}:v=0:a=1[a]")
    _run(
        [
            *args,
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[a]",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            str(dest),
        ]
    )


def _slide_clip(image: Path, dest: Path, duration: float) -> None:
    frames = max(2, int(round(duration * FPS)))
    zoom = f"1+0.045*on/{max(1, frames - 1)}"
    _run(
        [
            "-loop",
            "1",
            "-i",
            str(image),
            "-vf",
            (
                f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
                f"crop={WIDTH}:{HEIGHT},format=gbrp,"
                f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p,eq=brightness=-0.07"
            ),
            "-frames:v",
            str(frames),
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(FPS),
            str(dest),
        ]
    )


def _xfade(left: Path, right: Path, dest: Path, left_sec: float, crossfade: float) -> None:
    offset = max(0.0, left_sec - crossfade)
    _run(
        [
            "-i",
            str(left),
            "-i",
            str(right),
            "-filter_complex",
            f"[0:v][1:v]xfade=transition=fade:duration={crossfade:.3f}:offset={offset:.3f}[v]",
            "-map",
            "[v]",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(FPS),
            str(dest),
        ]
    )


def render_slides(images: list[Path], audio_sec: float, dest: Path, visual: dict[str, object], work: Path) -> None:
    durations, crossfade = slide_durations(
        len(images),
        audio_sec,
        float(visual["slide_sec"]),
        float(visual["crossfade_sec"]),
    )
    work.mkdir(parents=True, exist_ok=True)
    clips: list[Path] = []
    print(f"Short кадры: {len(images)}, crossfade {crossfade:.2f} с", flush=True)
    for index, image in enumerate(images):
        clip = work / f"slide_{index:03d}.mp4"
        _slide_clip(image, clip, durations[index])
        clips.append(clip)
    if len(clips) == 1:
        clips[0].replace(dest)
        return
    current = clips[0]
    current_sec = _probe(current)
    temps: list[Path] = []
    try:
        for index, clip in enumerate(clips[1:], start=1):
            nxt = dest if index == len(clips) - 1 else work / f"join_{index:03d}.mp4"
            _xfade(current, clip, nxt, current_sec, crossfade)
            if nxt != dest:
                temps.append(nxt)
            current = nxt
            current_sec = _probe(current)
    finally:
        for temp in temps:
            temp.unlink(missing_ok=True)
        for clip in clips:
            clip.unlink(missing_ok=True)


def _draw_block(cues_dir: Path, cue: Cue, visual: dict[str, object], font: Path) -> list[str]:
    native_size = int(visual["font_size"])
    target_size = int(visual["target_font_size"])
    y_ratio = float(visual["subtitle_y_ratio"])
    native_color = "0xF7F3EA"
    accent = "0xF0D78C"
    if cue.kind == "target":
        lines = [(line, target_size, accent) for line in wrap_lines(cue.text, max(10, int(820 / (target_size * 0.52))))]
        lines += [(line, native_size, native_color) for line in wrap_lines(cue.caption, max(12, int(860 / (native_size * 0.5))))]
    else:
        size = native_size
        lines = [(line, size, native_color) for line in wrap_lines(cue.text, max(12, int(860 / (size * 0.5))))]
    if not lines:
        return []
    y = subtitle_origin(len(lines), max(size for _, size, _ in lines), y_ratio)
    filters: list[str] = []
    cursor = y
    for index, (line, size, color) in enumerate(lines):
        text_path = cues_dir / f"{cue.kind}_{int(cue.start * 100)}_{index}.txt"
        text_path.write_text(line, encoding="utf-8")
        filters.append(
            "drawtext="
            f"fontfile='{_filter_path(font)}':"
            f"textfile='{_filter_path(text_path)}':"
            f"fontsize={size}:fontcolor={color}:"
            "box=1:boxcolor=black@0.38:boxborderw=16:"
            "shadowcolor=black@0.65:shadowx=2:shadowy=2:"
            f"x=(w-text_w)/2:y={cursor}:"
            f"enable='between(t\\,{cue.start:.3f}\\,{cue.end:.3f})'"
        )
        cursor += int(size * 1.28)
    return filters


def burn_and_mux(
    slides: Path,
    voice: Path,
    ambient: Path | None,
    cues: list[Cue],
    dest: Path,
    visual: dict[str, object],
    work: Path,
) -> None:
    font = _font()
    cues_dir = work / "cues"
    cues_dir.mkdir(parents=True, exist_ok=True)
    filters: list[str] = []
    for cue in cues:
        filters.extend(_draw_block(cues_dir, cue, visual, font))
    if filters:
        video_chain = f"[0:v]{','.join(filters)}[v]"
    else:
        video_chain = "[0:v]null[v]"
    duration = _probe(voice)
    args = ["-i", str(slides), "-i", str(voice)]
    if ambient is not None:
        fade_out = max(0.2, duration - 1.1)
        volume = float(visual["ambient_volume"])
        audio = (
            f"[2:a]afade=t=in:st=0:d=0.7,afade=t=out:st={fade_out:.3f}:d=1.0,volume={volume:.4f}[amb];"
            f"[1:a][amb]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]"
        )
        args += ["-i", str(ambient)]
    else:
        audio = "[1:a]anull[a]"
    args += [
        "-filter_complex",
        video_chain + ";" + audio,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-t",
        f"{duration:.3f}",
        "-r",
        str(FPS),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-shortest",
        str(dest),
    ]
    _run(args)


def _ambient_bed(episode_dir: Path, duration: float, dest: Path) -> Path | None:
    from ambient_tail import video_ambient_bed

    try:
        bed, _volume, _label = video_ambient_bed(episode_dir, duration, dest, salt="short")
    except RuntimeError as exc:
        print(f"Short без фона: {exc}", flush=True)
        return None
    return bed


def render_short(episode_dir: Path) -> Path:
    episode_dir = episode_dir.resolve()
    visual, texts = render_inputs(episode_dir)
    images = list_episode_images(episode_dir)
    if not images:
        raise RuntimeError(f"В {episode_dir / 'images'} нет картинок для Short.")
    print(f"Short: {len(images)} кадров, атмосфера «{texts['atmosphere_text'][:48]}»", flush=True)
    voice, cues = asyncio.run(build_voice(episode_dir, texts))
    duration = _probe(voice)
    work = episode_dir / ".video_cache" / "short"
    work.mkdir(parents=True, exist_ok=True)
    slides = work / "slides.mp4"
    render_slides(images, duration, slides, visual, work)
    ambient = _ambient_bed(episode_dir, duration, work / "ambient.m4a")
    dest = episode_dir / SHORT_NAME
    burn_and_mux(slides, voice, ambient, cues, dest, visual, work)
    save_episode_shorts(episode_dir, {"output": SHORT_NAME})
    print(f"Готово: {dest}", flush=True)
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Собрать вертикальный промо-Short эпизода.")
    parser.add_argument("episode", type=Path, help="Папка эпизода")
    args = parser.parse_args(argv)
    try:
        render_short(args.episode)
    except (RuntimeError, FileNotFoundError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
