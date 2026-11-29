"""Субтитры по реальному таймлайну озвучки: mp3 реплик и паузы из PLAYLIST_SEQUENCE.

[IMAGE] и [PAUSE] в текст не попадают. Длительность речи — probe уже собранного
фрагмента (с учётом speed_mult), длительность паузы — probe файла тишины.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ambient_tail import probe_duration
from isekai_config import load_isekai_settings, speech_pitch, speech_speed_bias
from isekai_voice import Step, _take_path, _voices_for

SRT_NAME = "subtitles_bilingual.srt"
TRANSCRIPT_NAME = "clean_transcript.txt"
WRAP_AT = 84


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


def srt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def wrap_subtitle(text: str, width: int = WRAP_AT) -> str:
    """Длинную реплику — на две строки одного блока, разрыв ближе к середине."""
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) <= width:
        return flat
    mid = len(flat) // 2
    spaces = [i for i, ch in enumerate(flat) if ch == " "]
    if not spaces:
        return flat[:mid].rstrip() + "\n" + flat[mid:].lstrip()
    break_at = min(spaces, key=lambda i: (abs(i - mid), i))
    left = flat[:break_at].strip()
    right = flat[break_at:].strip()
    if not left or not right:
        return flat
    return f"{left}\n{right}"


def fragment_path(cache: Path, step: Step, voices: dict[str, str], bias: float, pitch: str) -> Path | None:
    """Тот же файл, который попадает в склейку voiceover. Кадр — не звук."""
    if step.line is None:
        if step.seconds <= 0:
            return None
        ms = round(float(step.seconds) * 1000)
        return cache / f"silence_{ms}.mp3"
    line = step.line
    voice = voices[line.role]
    source = _take_path(cache, line, voice, bias, pitch)
    if abs(step.speed_mult - 1.0) < 1e-9:
        return source
    return source.with_name(f"{source.stem}_x{format(step.speed_mult, 'g')}.mp3")


def resolve_audio(cache: Path, step: Step, voices: dict[str, str], bias: float, pitch: str) -> Path | None:
    """Точное имя из текущих настроек, иначе последний mp3 этой реплики в кэше.

    Хеш в имени зависит от голоса и текста. Если конфиг изменился после озвучки,
    файл со старым хешем всё равно лежит в audio_cache — берём его.
    """
    exact = fragment_path(cache, step, voices, bias, pitch)
    if exact is None:
        return None
    if exact.is_file() and exact.stat().st_size > 0:
        return exact
    if step.line is None:
        return exact
    line = step.line
    prefix = f"{line.chunk_id}_{line.role}_"
    stored = [
        path
        for path in cache.glob(prefix + "*.mp3")
        if path.is_file()
        and path.stat().st_size > 0
        and not re.search(r"_x\d+(?:\.\d+)?$", path.stem)
    ]
    if not stored:
        return exact
    source = max(stored, key=lambda path: path.stat().st_mtime)
    if abs(step.speed_mult - 1.0) < 1e-9:
        return source
    tempo = source.with_name(f"{source.stem}_x{format(step.speed_mult, 'g')}.mp3")
    if tempo.is_file() and tempo.stat().st_size > 0:
        return tempo
    return source


def _duration(path: Path, fallback: float) -> float:
    if path.is_file() and path.stat().st_size > 0:
        probed = probe_duration(path)
        if probed > 0:
            return probed
    return max(0.0, fallback)


def build_cues(episode_dir: Path, plan: list[Step], *, lead_sec: float = 0.0) -> list[Cue]:
    settings = load_isekai_settings(episode_dir)
    bias = speech_speed_bias(settings)
    pitch = speech_pitch(settings)
    voices = _voices_for(plan, settings)
    cache = episode_dir / "audio_cache"
    cursor = max(0.0, float(lead_sec))
    cues: list[Cue] = []
    for step in plan:
        path = resolve_audio(cache, step, voices, bias, pitch)
        if path is None:
            continue
        if step.line is None:
            cursor += _duration(path, step.seconds)
            continue
        duration = _duration(path, 0.0)
        if duration <= 0:
            continue
        cues.append(Cue(cursor, cursor + duration, step.line.text))
        cursor += duration
    return cues


def render_srt(cues: list[Cue]) -> str:
    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        blocks.append(
            f"{index}\n{srt_timestamp(cue.start)} --> {srt_timestamp(cue.end)}\n{wrap_subtitle(cue.text)}\n"
        )
    return "\n".join(blocks) + ("\n" if blocks else "")


def render_transcript(cues: list[Cue]) -> str:
    lines = [re.sub(r"\s+", " ", cue.text).strip() for cue in cues]
    body = "\n".join(line for line in lines if line)
    return body + ("\n" if body else "")


def write_from_script(episode_dir: Path, *, lead_sec: float = 0.0) -> tuple[Path, Path] | None:
    """Полный PLAYLIST_SEQUENCE из script.md. Не isekai-сценарий — ничего не пишет."""
    from isekai_voice import build_plan, is_isekai_script

    script = episode_dir / "script.md"
    if not script.is_file():
        return None
    text = script.read_text(encoding="utf-8-sig")
    if not is_isekai_script(text):
        return None
    try:
        plan = build_plan(text)
    except SystemExit as exc:
        print(f"Субтитры пропущены: {exc}")
        return None
    return write_episode_captions(episode_dir, plan, lead_sec=lead_sec)


def write_episode_captions(episode_dir: Path, plan: list[Step], *, lead_sec: float = 0.0) -> tuple[Path, Path]:
    cues = build_cues(episode_dir, plan, lead_sec=lead_sec)
    srt_path = episode_dir / SRT_NAME
    text_path = episode_dir / TRANSCRIPT_NAME
    srt_path.write_text(render_srt(cues), encoding="utf-8")
    text_path.write_text(render_transcript(cues), encoding="utf-8")
    shift = f", сдвиг интро {lead_sec:.2f} с" if lead_sec > 0.05 else ""
    print(f"Субтитры: {len(cues)} реплик -> {srt_path.name}, {text_path.name}{shift}")
    return srt_path, text_path
