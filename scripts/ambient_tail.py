"""Уникальный эмбиент-хвост после озвучки.

Берёт файлы из assets/ambient/<категория>, режет на куски 10–25 мин,
перемешивает по seed имени папки эпизода и склеивает через acrossfade.
Под речь кладётся отдельная дорожка той же библиотеки, в конце ролика — fade out.
"""

from __future__ import annotations

import hashlib
import random
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AMBIENT_ROOT = ROOT / "assets" / "ambient"
AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}

MIN_SEGMENT_SEC = 10 * 60
MAX_SEGMENT_SEC = 25 * 60
SEGMENT_XFADE_MIN = 4.0
SEGMENT_XFADE_MAX = 6.0
JOIN_XFADE_MIN = 5.0
JOIN_XFADE_MAX = 8.0
END_FADE_SEC = 15.0
VOLUME_JITTER_DB = 1.5
TONE_JITTER_DB = 1.2
MAX_SEGMENTS = 2400
CHUNK_SIZE = 6

DIM_START_SEC = 37.5 * 60
DIM_FADE_SEC = 90.0
DIM_LEVEL = 0.50

CATEGORY_LABELS = {
    "mix": "Случайный микс",
    "none": "Без фона",
    "rain": "Дождь",
    "fireplace": "Очаг",
    "night_wind": "Ночной ветер",
    "water": "Вода",
    "space": "Космос",
}


@dataclass(frozen=True)
class AmbientTailSettings:
    enabled: bool
    target_total_sec: float
    category: str
    volume: float
    voice_fade_out_sec: float
    # False = затемнение только с начала эмбиент-хвоста, не во время речи
    dim_during_speech: bool = True
    dim_min_brightness: float = DIM_LEVEL
    dim_start_sec: float = DIM_START_SEC
    dim_fade_sec: float = DIM_FADE_SEC
    categories: tuple[str, ...] = ()
    layers: int = 1
    tracks: tuple[str, ...] = ()


@dataclass(frozen=True)
class AmbientSegment:
    path: Path
    start_sec: float
    duration_sec: float
    gain_db: float
    tone_db: float
    xfade_sec: float
    lead_sec: float = 0.0
    tail_sec: float = 0.0


def category_label(slug: str) -> str:
    return CATEGORY_LABELS.get(slug, slug.replace("_", " "))


def bed_categories(category: str, selected: tuple[str, ...] | list[str]) -> list[str]:
    """Какие папки фона играть. Пустой список — без звука. mix — все папки."""
    cleaned = []
    for item in selected:
        name = safe_category(str(item))
        if name in {"none", "mix"} or name in cleaned:
            continue
        cleaned.append(name)
    if cleaned:
        return cleaned
    single = safe_category(category)
    if single == "none":
        return []
    if single == "mix":
        return list_ambient_categories()
    return [single]


def place_window(file_dur: float, audible: float, rng: random.Random) -> float:
    """Откуда читать файл. Чаще из середины: не с нуля и не до самого конца."""
    audible = min(max(0.2, audible), file_dur)
    spare = file_dur - audible
    if spare <= 0.2:
        return 0.0
    margin = min(spare * 0.45, max(20.0, min(180.0, file_dur * 0.08)))
    if spare <= margin * 2 + 0.5:
        return rng.uniform(0.0, spare)
    roll = rng.random()
    if roll < 0.18:
        return rng.uniform(0.0, margin)
    if roll < 0.36:
        return rng.uniform(spare - margin, spare)
    return rng.uniform(margin, spare - margin)


def slot_edges(slot: float, rng: random.Random, *, first: bool, last: bool) -> tuple[float, float]:
    """Пауза до входа звука и до конца отрезка. На краях ролика пауза чаще."""
    if slot < 8.0:
        return 0.0, 0.0
    cap = slot * 0.34

    def edge(boundary: bool) -> float:
        if rng.random() < (0.16 if boundary else 0.28):
            return 0.0
        return rng.uniform(min(8.0, cap), cap)

    lead = edge(first)
    tail = edge(last)
    floor = min(slot * 0.42, max(4.0, slot - 1.0))
    if slot - lead - tail < floor and lead + tail > 0:
        overflow = floor - (slot - lead - tail)
        share = lead + tail
        lead = max(0.0, lead - overflow * lead / share)
        tail = max(0.0, tail - overflow * tail / share)
    return lead, tail


def choose_simultaneous(names: list[str], count: int, rng: random.Random, previous: frozenset[str] | None) -> list[str]:
    """Случайные разные категории. То же сочетание подряд не повторяем, если есть другое."""
    pool = list(dict.fromkeys(names))
    k = max(1, min(int(count), len(pool)))
    if len(pool) == k:
        picked = pool[:]
        rng.shuffle(picked)
        return picked
    for _ in range(8):
        rng.shuffle(pool)
        picked = pool[:k]
        if previous is None or frozenset(picked) != previous:
            return picked
    return pool[:k]


def list_ambient_categories(root: Path | None = None) -> list[str]:
    base = root or AMBIENT_ROOT
    if not base.is_dir():
        return []
    names = [
        path.name
        for path in base.iterdir()
        if path.is_dir() and not path.name.startswith(".")
    ]
    return sorted(names, key=str.lower)


def safe_category(category: str) -> str:
    text = (category or "mix").strip()
    if text.lower() in {"none", "off"}:
        return "none"
    if text.lower() in {"", "mix", "random"}:
        return "mix"
    if any(token in text for token in ("/", "\\", "..")):
        return "mix"
    return text


def _audio_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    found: list[Path] = []
    for path in folder.rglob("*"):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        found.append(path)
    return sorted(found, key=lambda item: item.as_posix().lower())


def list_ambient_tracks(root: Path | None = None) -> list[str]:
    """Все аудио в корне и во вложенных папках, пути относительно библиотеки."""
    base = root or AMBIENT_ROOT
    if not base.is_dir():
        return []
    return [path.relative_to(base).as_posix() for path in _audio_files(base)]


def track_label(rel: str) -> str:
    path = Path(rel)
    stem = path.stem.replace("_", " ")
    parent = path.parent.as_posix()
    if parent in {"", "."}:
        return stem
    if path.parent.parent.as_posix() in {"", "."}:
        folder = category_label(path.parent.name)
    else:
        folder = parent.replace("_", " ")
    return f"{folder} — {stem}"


def resolve_ambient_tracks(rels: tuple[str, ...] | list[str], root: Path | None = None) -> list[Path]:
    base = (root or AMBIENT_ROOT).resolve()
    found: list[Path] = []
    seen: set[Path] = set()
    for rel in rels:
        parts = [part for part in str(rel).replace("\\", "/").split("/") if part and part != "."]
        if not parts or any(part == ".." for part in parts):
            continue
        path = base.joinpath(*parts).resolve()
        if path in seen or not path.is_file() or path.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        if base not in path.parents:
            continue
        seen.add(path)
        found.append(path)
    return found


def collect_tracks(category: str, root: Path | None = None) -> list[Path]:
    base = root or AMBIENT_ROOT
    cat = safe_category(category)
    files: list[Path] = []
    if cat == "mix":
        files.extend(_audio_files(base))
        for name in list_ambient_categories(base):
            files.extend(_audio_files(base / name))
    else:
        files.extend(_audio_files(base / cat))
    unique = {path.resolve(): path for path in files}
    return [unique[key] for key in sorted(unique, key=lambda item: str(item).lower())]


def episode_seed(episode_dir: Path, salt: str) -> int:
    digest = hashlib.sha256(f"{episode_dir.name}:{salt}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


def tail_seconds(voice_sec: float, settings: AmbientTailSettings) -> float:
    if not settings.enabled or settings.target_total_sec <= 0 or voice_sec <= 0:
        return 0.0
    return max(0.0, settings.target_total_sec - voice_sec)


def dim_start_for(
    voice_sec: float,
    *,
    dim_during_speech: bool = True,
    dim_start_sec: float | None = None,
) -> float:
    """Момент старта затемнения по шкале времени ролика.

    dim_during_speech=True (сон): с dim_start_sec или с начала хвоста — что наступит раньше.
    dim_during_speech=False: только с конца озвучки (начало эмбиент-хвоста).
    """
    voice_sec = max(0.0, voice_sec)
    if not dim_during_speech:
        return voice_sec
    start = float(dim_start_sec if dim_start_sec is not None else DIM_START_SEC)
    return min(max(0.0, start), voice_sec)


def brightness_at(
    t: float,
    dim_start: float,
    *,
    dim_floor: float | None = None,
    dim_fade_sec: float | None = None,
) -> float:
    floor = float(dim_floor if dim_floor is not None else DIM_LEVEL)
    floor = min(1.0, max(0.05, floor))
    fade = float(dim_fade_sec if dim_fade_sec is not None else DIM_FADE_SEC)
    fade = max(1.0, fade)
    if t <= dim_start:
        return 1.0
    if t >= dim_start + fade:
        return floor
    progress = (t - dim_start) / fade
    smooth = progress * progress * (3.0 - 2.0 * progress)
    return 1.0 + (floor - 1.0) * smooth


def describe_tail(
    voice_sec: float | None,
    *,
    enabled: bool,
    target_minutes: float,
    estimated_voice_sec: float | None = None,
) -> str:
    if voice_sec is None:
        base = float(estimated_voice_sec or 0)
        speech = (
            f"речи ещё нет, оценка {base / 60:.0f} мин"
            if estimated_voice_sec
            else "речи ещё нет"
        )
        source = "оценка сценария"
    else:
        base = voice_sec
        speech = f"речь {voice_sec / 60:.1f} мин"
        source = "voiceover.mp3"
    if not enabled or target_minutes <= 0:
        return f"{speech}. Хвост не добавляется."
    tail = max(0.0, target_minutes * 60.0 - base)
    if tail <= 0:
        return (
            f"{speech} ({source}). Цель {target_minutes:.0f} мин не длиннее речи — хвост 0 мин."
        )
    total = base + tail
    return (
        f"{speech} ({source}). Хвост {tail / 60:.1f} мин. Итог {total / 60:.1f} мин."
    )


def render_selection_ambient(
    episode_dir: Path,
    categories: list[str],
    layer_count: int,
    duration_sec: float,
    output: Path,
    salt: str,
    files: list[Path] | None = None,
) -> Path:
    pools: dict[str, list[tuple[Path, float]]] = {}
    if files:
        for path in files:
            loaded = load_track_durations([path])
            if loaded:
                pools[path.as_posix()] = loaded
    else:
        for name in categories:
            loaded = load_track_durations(collect_tracks(name))
            if loaded:
                pools[name] = loaded
    if not pools:
        raise RuntimeError(
            "Нет выбранных аудио в assets/ambient/. Положите mp3/wav/m4a без речи."
        )
    names = list(pools)
    layers = max(1, min(int(layer_count), len(names)))
    rng = random.Random(episode_seed(episode_dir, salt))
    if layers == 1 and len(names) == 1:
        segments = plan_segments(pools[names[0]], duration_sec, rng)
        print(
            f"Эмбиент ({salt}): {len(segments)} сегментов, цель {duration_sec / 60:.1f} мин, "
            f"категория {names[0]}."
        )
        return render_segments(segments, output, duration_sec)
    plans = plan_rotating_layers(pools, duration_sec, layers, rng)
    if layers == 1:
        print(
            f"Эмбиент ({salt}): {len(plans[0])} смен по одному звуку, цель {duration_sec / 60:.1f} мин, "
            f"по очереди: {', '.join(names)}."
        )
        return render_segments(plans[0], output, duration_sec)
    temps: list[Path] = []
    try:
        beds: list[Path] = []
        for index, segments in enumerate(plans):
            layer_path = output.with_name(f"{output.stem}_layer{index}.m4a")
            temps.append(layer_path)
            render_segments(segments, layer_path, duration_sec)
            beds.append(layer_path)
        _mix_layer_files(beds, output, duration_sec)
    finally:
        for temp in temps:
            temp.unlink(missing_ok=True)
    print(
        f"Эмбиент ({salt}): {len(plans[0])} смен, одновременно {layers} из {len(names)} "
        f"({', '.join(names)}), цель {duration_sec / 60:.1f} мин."
    )
    return output


def video_ambient_bed(
    episode_dir: Path,
    duration_sec: float,
    output: Path,
    *,
    salt: str = "video",
) -> tuple[Path | None, float, str]:
    """Фон на длину видео: (файл, громкость, подпись категорий).

    None значит, что фон выключен или в выбранных папках нет записей.
    """
    settings = settings_from_episode(episode_dir)
    volume = settings.volume
    chosen = resolve_ambient_tracks(settings.tracks)
    if settings.tracks:
        if not chosen or duration_sec <= 0.5:
            return None, volume, "none"
        output.parent.mkdir(parents=True, exist_ok=True)
        bed = render_selection_ambient(
            episode_dir,
            [],
            settings.layers,
            duration_sec,
            output,
            salt,
            files=chosen,
        )
        label = chosen[0].stem if len(chosen) == 1 else "mix"
        return bed, volume, label
    if (
        not settings.categories
        and settings.category == "mix"
        and settings.layers <= 1
        and duration_sec > 0.5
        and collect_tracks("mix")
    ):
        output.parent.mkdir(parents=True, exist_ok=True)
        bed = render_unique_ambient(episode_dir, "mix", duration_sec, output, salt)
        return bed, volume, "mix"
    resolved = bed_categories(settings.category, settings.categories)
    categories = [name for name in resolved if collect_tracks(name)]
    if not categories or duration_sec <= 0.5:
        label = "none" if not resolved else (resolved[0] if len(resolved) == 1 else "mix")
        return None, volume, label
    output.parent.mkdir(parents=True, exist_ok=True)
    bed = render_selection_ambient(
        episode_dir,
        categories,
        settings.layers,
        duration_sec,
        output,
        salt,
    )
    label = categories[0] if len(categories) == 1 else "mix"
    return bed, volume, label


def settings_from_episode(episode_dir: Path) -> AmbientTailSettings:
    from episode_timing import episode_timing_from_config

    timing = episode_timing_from_config(episode_dir)
    return AmbientTailSettings(
        enabled=bool(timing["ambient_tail_enabled"]),
        target_total_sec=float(timing["target_total_minutes"]) * 60.0,
        category=safe_category(str(timing["ambient_category"])),
        volume=float(timing["ambient_volume"]),
        voice_fade_out_sec=float(timing["voice_fade_out_sec"]),
        dim_during_speech=bool(timing.get("dim_during_speech", True)),
        dim_min_brightness=float(timing.get("dim_min_brightness", DIM_LEVEL)),
        dim_start_sec=float(timing.get("dim_start_sec", DIM_START_SEC)),
        dim_fade_sec=float(timing.get("dim_fade_sec", DIM_FADE_SEC)),
        categories=tuple(timing.get("ambient_categories") or ()),
        layers=max(1, int(timing.get("ambient_layers") or 1)),
        tracks=tuple(timing.get("ambient_tracks") or ()),
    )


def timeline_length(segments: list[AmbientSegment]) -> float:
    if not segments:
        return 0.0
    total = segments[0].duration_sec
    for segment in segments[1:]:
        total += segment.duration_sec - segment.xfade_sec
    return total


def plan_segments(
    tracks: list[tuple[Path, float]],
    target_sec: float,
    rng: random.Random,
) -> list[AmbientSegment]:
    usable = [(path, dur) for path, dur in tracks if dur >= 1.0]
    if target_sec <= 0:
        return []
    if not usable:
        raise RuntimeError("В библиотеке эмбиента нет файлов длиннее 1 секунды.")

    deck = list(usable)
    rng.shuffle(deck)
    index = 0
    planned: list[AmbientSegment] = []
    stalls = 0
    while timeline_length(planned) < target_sec - 0.2:
        if len(planned) >= MAX_SEGMENTS:
            raise RuntimeError(
                "Эмбиент слишком короткий: чтобы набрать хвост, нужно больше длинных записей "
                f"(сейчас уже {len(planned)} сегментов)."
            )
        if index >= len(deck):
            rng.shuffle(deck)
            index = 0
        path, dur = deck[index]
        index += 1
        hi = min(MAX_SEGMENT_SEC, dur)
        lo = min(MIN_SEGMENT_SEC, hi)
        seg_len = hi if hi - lo < 0.05 else rng.uniform(lo, hi)
        xfade = 0.0
        if planned:
            xfade = rng.uniform(SEGMENT_XFADE_MIN, SEGMENT_XFADE_MAX)
            xfade = min(xfade, planned[-1].duration_sec * 0.45, seg_len * 0.45)
        remaining = target_sec - timeline_length(planned)
        add = seg_len - xfade
        if add > remaining:
            seg_len = remaining + xfade
            if planned:
                xfade = min(xfade, planned[-1].duration_sec * 0.45, seg_len * 0.45)
            add = seg_len - xfade
        if add < 0.25 or seg_len < 0.5:
            stalls += 1
            if stalls > len(usable) * 3:
                raise RuntimeError("Не удалось набрать длительность эмбиента из текущих файлов.")
            continue
        stalls = 0
        closing = add >= remaining - 0.2
        lead, tail = slot_edges(seg_len, rng, first=not planned, last=closing)
        audible = max(0.5, min(dur, seg_len - lead - tail))
        if lead + audible > seg_len:
            lead = max(0.0, seg_len - audible)
            tail = 0.0
        else:
            tail = max(0.0, seg_len - lead - audible)
        planned.append(
            AmbientSegment(
                path=path,
                start_sec=place_window(dur, audible, rng),
                duration_sec=seg_len,
                gain_db=rng.uniform(-VOLUME_JITTER_DB, VOLUME_JITTER_DB),
                tone_db=rng.uniform(-TONE_JITTER_DB, TONE_JITTER_DB),
                xfade_sec=xfade,
                lead_sec=lead,
                tail_sec=tail,
            )
        )
    return planned


def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _require(proc: subprocess.CompletedProcess[str], what: str) -> None:
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg ({what}): {(proc.stderr or '')[-800:]}")


_PROBE_CACHE: dict[tuple[str, int, int], float] = {}


def probe_duration(path: Path) -> float:
    """Длительность файла. Повтор с тем же mtime не запускает ffmpeg."""
    try:
        stat = path.stat()
    except OSError:
        return 0.0
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    cached = _PROBE_CACHE.get(key)
    if cached is not None:
        return cached
    proc = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    import re

    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if not match:
        duration = 0.0
    else:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    _PROBE_CACHE[key] = duration
    if len(_PROBE_CACHE) > 64:
        _PROBE_CACHE.pop(next(iter(_PROBE_CACHE)))
    return duration


def _audible_sec(segment: AmbientSegment) -> float:
    return max(0.2, segment.duration_sec - segment.lead_sec - segment.tail_sec)


def _segment_filter(index: int, segment: AmbientSegment) -> str:
    audible = _audible_sec(segment)
    fade = min(1.8, audible / 4.0)
    lead_ms = max(0, int(round(segment.lead_sec * 1000)))
    return (
        f"[{index}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
        f"volume={segment.gain_db:.2f}dB,"
        f"equalizer=f=1400:t=q:w=1:g={segment.tone_db:.2f},"
        f"afade=t=in:st=0:d={fade:.3f},"
        f"afade=t=out:st={max(0.0, audible - fade):.3f}:d={fade:.3f},"
        f"adelay={lead_ms}|{lead_ms},"
        f"apad=whole_dur={segment.duration_sec:.3f}[s{index}]"
    )


def _render_chunk(segments: list[AmbientSegment], dest: Path) -> None:
    args: list[str] = []
    filters: list[str] = []
    for index, segment in enumerate(segments):
        args += [
            "-ss",
            f"{segment.start_sec:.3f}",
            "-t",
            f"{_audible_sec(segment):.3f}",
            "-i",
            str(segment.path),
        ]
        filters.append(_segment_filter(index, segment))
    last = "s0"
    for index in range(1, len(segments)):
        out = f"a{index}"
        xfade = max(0.05, segments[index].xfade_sec)
        filters.append(
            f"[{last}][s{index}]acrossfade=d={xfade:.3f}:c1=tri:c2=tri[{out}]"
        )
        last = out
    dest.parent.mkdir(parents=True, exist_ok=True)
    proc = _run(
        [
            *args,
            "-filter_complex",
            ";".join(filters),
            "-map",
            f"[{last}]",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            str(dest),
        ]
    )
    _require(proc, dest.name)


def _acrossfade_files(left: Path, right: Path, dest: Path, xfade: float) -> None:
    proc = _run(
        [
            "-i",
            str(left),
            "-i",
            str(right),
            "-filter_complex",
            f"[0:a][1:a]acrossfade=d={max(0.05, xfade):.3f}:c1=tri:c2=tri[a]",
            "-map",
            "[a]",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            str(dest),
        ]
    )
    _require(proc, "acrossfade chunks")


def _trim_exact(source: Path, dest: Path, duration_sec: float) -> None:
    proc = _run(
        [
            "-i",
            str(source),
            "-af",
            f"atrim=0:{duration_sec:.3f},apad=whole_dur={duration_sec:.3f}",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            str(dest),
        ]
    )
    _require(proc, "trim ambient")


def render_segments(
    segments: list[AmbientSegment],
    output: Path,
    duration_sec: float,
) -> Path:
    if not segments:
        raise RuntimeError("Нет сегментов эмбиента для рендера.")
    output.parent.mkdir(parents=True, exist_ok=True)
    groups = [segments[index : index + CHUNK_SIZE] for index in range(0, len(segments), CHUNK_SIZE)]
    temps: list[Path] = []
    try:
        chunk_files: list[Path] = []
        for number, group in enumerate(groups):
            chunk = output.with_name(f"{output.stem}_chunk{number:03d}.m4a")
            _render_chunk(group, chunk)
            temps.append(chunk)
            chunk_files.append(chunk)
        acc = chunk_files[0]
        for number, (chunk, group) in enumerate(zip(chunk_files[1:], groups[1:]), start=1):
            joined = output.with_name(f"{output.stem}_join{number:03d}.m4a")
            _acrossfade_files(acc, chunk, joined, group[0].xfade_sec or 5.0)
            temps.append(joined)
            acc = joined
        if acc != output:
            _trim_exact(acc, output, duration_sec)
        else:
            trimmed = output.with_name(f"{output.stem}_exact.m4a")
            _trim_exact(acc, trimmed, duration_sec)
            temps.append(trimmed)
            trimmed.replace(output)
    finally:
        for temp in temps:
            temp.unlink(missing_ok=True)
    return output


def _draw_track(
    name: str,
    pools: dict[str, list[tuple[Path, float]]],
    cursors: dict[str, tuple[list[tuple[Path, float]], int]],
    rng: random.Random,
) -> tuple[Path, float]:
    deck, index = cursors[name]
    if index >= len(deck):
        deck = list(pools[name])
        rng.shuffle(deck)
        index = 0
    path, dur = deck[index]
    cursors[name] = (deck, index + 1)
    return path, dur


def plan_rotating_layers(
    pools: dict[str, list[tuple[Path, float]]],
    target_sec: float,
    layer_count: int,
    rng: random.Random,
) -> list[list[AmbientSegment]]:
    """Несколько дорожек одной длины. В каждом отрезке звучат разные категории, набор меняется."""
    names = [name for name, items in pools.items() if items]
    if not names or target_sec <= 0:
        return []
    plans: list[list[AmbientSegment]] = [[] for _ in range(max(1, min(int(layer_count), len(names))))]
    cursors: dict[str, tuple[list[tuple[Path, float]], int]] = {name: ([], 0) for name in names}
    previous: frozenset[str] | None = None
    stalls = 0
    while timeline_length(plans[0]) < target_sec - 0.2:
        if len(plans[0]) >= MAX_SEGMENTS:
            raise RuntimeError(
                "Эмбиент слишком короткий: чтобы набрать длину ролика, нужно больше длинных записей."
            )
        picked = choose_simultaneous(names, len(plans), rng, previous)
        chosen: list[tuple[Path, float]] = []
        for name in picked:
            chosen.append(_draw_track(name, pools, cursors, rng))
        hi = min(MAX_SEGMENT_SEC, *(dur for _, dur in chosen))
        lo = min(MIN_SEGMENT_SEC, hi)
        if hi < 1.0:
            stalls += 1
            if stalls > len(names) * 6:
                raise RuntimeError("Не удалось набрать длительность эмбиента из текущих файлов.")
            continue
        seg_len = hi if hi - lo < 0.05 else rng.uniform(lo, hi)
        xfade = 0.0
        if plans[0]:
            xfade = rng.uniform(SEGMENT_XFADE_MIN, SEGMENT_XFADE_MAX)
            xfade = min(xfade, plans[0][-1].duration_sec * 0.45, seg_len * 0.45)
        remaining = target_sec - timeline_length(plans[0])
        if seg_len - xfade > remaining:
            seg_len = remaining + xfade
            xfade = min(xfade, seg_len * 0.45) if plans[0] else 0.0
        if seg_len - xfade < 0.25 or seg_len < 0.5 or seg_len > hi + 0.01:
            stalls += 1
            if stalls > len(names) * 8:
                raise RuntimeError("Не удалось набрать длительность эмбиента из текущих файлов.")
            continue
        stalls = 0
        previous = frozenset(picked)
        closing = seg_len - xfade >= remaining - 0.2
        for layer, (path, dur) in enumerate(chosen):
            lead, tail = slot_edges(seg_len, rng, first=not plans[layer], last=closing)
            audible = max(0.5, min(dur, seg_len - lead - tail))
            if lead + audible > seg_len:
                lead = max(0.0, seg_len - audible)
                tail = 0.0
            else:
                tail = max(0.0, seg_len - lead - audible)
            plans[layer].append(
                AmbientSegment(
                    path=path,
                    start_sec=place_window(dur, audible, rng),
                    duration_sec=seg_len,
                    gain_db=rng.uniform(-VOLUME_JITTER_DB, VOLUME_JITTER_DB),
                    tone_db=rng.uniform(-TONE_JITTER_DB, TONE_JITTER_DB),
                    xfade_sec=xfade,
                    lead_sec=lead,
                    tail_sec=tail,
                )
            )
    return plans


def _mix_layer_files(layers: list[Path], dest: Path, duration_sec: float) -> None:
    count = len(layers)
    args: list[str] = []
    filters: list[str] = []
    gain = 1.0 / count
    for index, path in enumerate(layers):
        args += ["-i", str(path)]
        filters.append(f"[{index}:a]volume={gain:.4f}[v{index}]")
    inputs = "".join(f"[v{index}]" for index in range(count))
    filters.append(
        f"{inputs}amix=inputs={count}:duration=longest:dropout_transition=0:normalize=0,"
        f"atrim=0:{duration_sec:.3f},apad=whole_dur={duration_sec:.3f}[a]"
    )
    proc = _run(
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
    _require(proc, dest.name)


def load_track_durations(paths: list[Path]) -> list[tuple[Path, float]]:
    loaded: list[tuple[Path, float]] = []
    for path in paths:
        dur = probe_duration(path)
        if dur >= 1.0:
            loaded.append((path, dur))
    return loaded


def render_unique_ambient(
    episode_dir: Path,
    category: str,
    duration_sec: float,
    output: Path,
    salt: str,
) -> Path:
    tracks = collect_tracks(category)
    if not tracks:
        folder = "assets/ambient/" if safe_category(category) == "mix" else f"assets/ambient/{safe_category(category)}/"
        raise RuntimeError(
            f"Нет аудио в {folder}. Положите mp3/wav/m4a без речи или выберите другую категорию."
        )
    loaded = load_track_durations(tracks)
    rng = random.Random(episode_seed(episode_dir, salt))
    segments = plan_segments(loaded, duration_sec, rng)
    print(
        f"Эмбиент ({salt}): {len(segments)} сегментов, цель {duration_sec / 60:.1f} мин, "
        f"категория {safe_category(category)}."
    )
    return render_segments(segments, output, duration_sec)


def mix_voice_with_tail(
    *,
    episode_dir: Path,
    video: Path,
    voice: Path,
    bed: Path,
    tail: Path,
    voice_dur: float,
    total_dur: float,
    volume: float,
    voice_fade_sec: float,
    output: Path,
    lead_sec: float = 0.0,
) -> None:
    """Тихий фон под речь, crossfade 5–8 с в хвост, fade out последние 15 с.

    lead_sec сдвигает речь: эмбиент при этом уже звучит с 00:00.
    total_dur — длина готового видео, уже вместе с интро.
    """
    rng = random.Random(episode_seed(episode_dir, "join"))
    tail_dur = probe_duration(tail)
    xfade = rng.uniform(JOIN_XFADE_MIN, JOIN_XFADE_MAX)
    xfade = min(xfade, max(0.4, voice_dur * 0.45), max(0.4, tail_dur * 0.45))
    fade = min(max(0.0, voice_fade_sec), max(0.0, voice_dur * 0.9))
    lead = max(0.0, float(lead_sec))
    speech_end = voice_dur + lead
    end_fade = END_FADE_SEC if total_dur >= 60 else min(END_FADE_SEC, max(0.4, total_dur * 0.2))
    end_st = max(0.0, total_dur - end_fade)
    vol = max(0.05, min(0.30, volume))
    fade_at = max(0.0, speech_end - fade)
    if lead > 0.02:
        lead_ms = int(round(lead * 1000))
        voice_head = f"[1:a]aformat=channel_layouts=stereo,adelay={lead_ms}|{lead_ms}"
    else:
        voice_head = "[1:a]anull"
    if fade > 0.05:
        voice_chain = f"{voice_head},afade=t=out:st={fade_at:.3f}:d={fade:.3f}[voice]"
    else:
        voice_chain = f"{voice_head}[voice]"
    bed_chain = f"[2:a]volume={vol:.4f}"
    if lead > 0.02:
        bed_chain += ",afade=t=in:st=0:d=1.5"
    bed_chain += f",atrim=0:{speech_end:.3f},asetpts=PTS-STARTPTS[bed]"
    graph = ";".join(
        [
            voice_chain,
            bed_chain,
            f"[3:a]volume={vol:.4f},atrim=0:{max(tail_dur, 0.1):.3f},asetpts=PTS-STARTPTS[tail]",
            "[voice][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]",
            f"[mix][tail]acrossfade=d={xfade:.3f}:c1=tri:c2=tri[joined]",
            f"[joined]afade=t=out:st={end_st:.3f}:d={end_fade:.3f}[a]",
        ]
    )
    print(
        f"Сведение: фон {vol:.0%} под речь, переход в хвост {xfade:.1f} с, "
        f"затухание в конце {end_fade:.1f} с."
    )
    proc = _run(
        [
            "-i",
            str(video),
            "-i",
            str(voice),
            "-stream_loop",
            "-1",
            "-i",
            str(bed),
            "-i",
            str(tail),
            "-filter_complex",
            graph,
            "-map",
            "0:v",
            "-map",
            "[a]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-t",
            f"{total_dur:.3f}",
            "-threads",
            "2",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )
    _require(proc, "mix tail")
