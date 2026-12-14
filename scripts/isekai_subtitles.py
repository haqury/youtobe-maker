"""Субтитры по реальному таймлайну озвучки: mp3 реплик и паузы из PLAYLIST_SEQUENCE.

[IMAGE] и [PAUSE] в текст не попадают. Длительность речи — probe уже собранного
фрагмента (с учётом speed_mult), длительность паузы — probe файла тишины.

Вшитый слой — карточка по центру с плавным появлением, только пока звучит
фраза изучаемого языка из сценария. Тайминг берётся из subtitles_bilingual.srt.
Если файла нет — из длин mp3 (target_cards.ass). Английский рассказ и перевод
отдельной строкой в кадр не попадают.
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
ASS_NAME = "target_cards.ass"
BURN_ASS_NAME = "burned_subtitles.ass"
BURN_FONT_SIZE = 30
BURN_MIN_FONT = 18
BURN_MARGIN_L = 90
BURN_MARGIN_R = 90
BURN_MARGIN_V = 42
BURN_SIDE_PAD = 16
_SRT_TIME = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)
WRAP_AT = 84
CARD_TARGET_WRAP = 34
CARD_GLOSS_WRAP = 46
FADE_IN_MS = 800
FADE_OUT_MS = 1100
PLAY_RES_X = 1280
PLAY_RES_Y = 720


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TargetCard:
    """Фраза изучаемого языка и перевод. Время — на таймлайне видео."""

    start: float
    end: float
    target: str
    translation: str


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


def _timeline(
    episode_dir: Path, plan: list[Step], *, lead_sec: float = 0.0
) -> list[tuple[Step, float, float]]:
    """Шаги, которые занимают время: (step, start, end). Кадр с нулём секунд пропускается."""
    settings = load_isekai_settings(episode_dir)
    bias = speech_speed_bias(settings)
    pitch = speech_pitch(settings)
    voices = _voices_for(plan, settings)
    cache = episode_dir / "audio_cache"
    cursor = max(0.0, float(lead_sec))
    spans: list[tuple[Step, float, float]] = []
    for step in plan:
        path = resolve_audio(cache, step, voices, bias, pitch)
        if path is None:
            continue
        if step.line is None:
            duration = _duration(path, step.seconds)
        else:
            duration = _duration(path, 0.0)
            if duration <= 0:
                continue
        spans.append((step, cursor, cursor + duration))
        cursor += duration
    return spans


def build_cues(episode_dir: Path, plan: list[Step], *, lead_sec: float = 0.0) -> list[Cue]:
    cues: list[Cue] = []
    for step, start, end in _timeline(episode_dir, plan, lead_sec=lead_sec):
        if step.line is None:
            continue
        cues.append(Cue(start, end, step.line.text))
    return cues


def is_spoken_target(role: str) -> bool:
    """Речь изучаемого языка, включая повтор. Банк переходов — не карточка."""
    low = role.lower()
    if low.startswith("transitions_bank"):
        return False
    if "_target_" in low:
        return True
    return low in {"mentor_target", "npc_target"}


def load_translations(episode_dir: Path) -> dict[str, str]:
    """Перевод по номеру реплики. Длинный native с тем же номером сюда не попадает."""
    script = episode_dir / "script.md"
    if not script.is_file():
        return {}
    from isekai_voice import parse_script

    blocks, _plays = parse_script(script.read_text(encoding="utf-8-sig"))
    found: dict[str, str] = {}
    for items in blocks.values():
        for item in items:
            role = getattr(item, "role", "")
            chunk_id = getattr(item, "chunk_id", "")
            text = getattr(item, "text", "")
            if role and chunk_id and "translate" in role.lower():
                found[str(chunk_id)] = str(text).strip()
    return found


def fade_ms(duration: float) -> tuple[int, int]:
    """Появление и затухание. На короткой карточке короче, чтобы текст успел прочитаться."""
    span = max(1, int(round(max(0.0, duration) * 1000)))
    enter = min(FADE_IN_MS, max(80, span // 5))
    leave = min(FADE_OUT_MS, max(80, span // 5))
    if enter + leave > span - 40:
        budget = max(40, span - 40)
        enter = max(40, int(budget * FADE_IN_MS / (FADE_IN_MS + FADE_OUT_MS)))
        leave = max(40, budget - enter)
    return enter, leave


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def load_target_phrases(episode_dir: Path) -> dict[str, tuple[str, str]]:
    """Текст целевой фразы из сценария → (как показать, перевод). Повтор той же фразы не затирает перевод."""
    script = episode_dir / "script.md"
    if not script.is_file():
        return {}
    from isekai_voice import parse_script

    blocks, _plays = parse_script(script.read_text(encoding="utf-8-sig"))
    glosses = load_translations(episode_dir)
    found: dict[str, tuple[str, str]] = {}
    for items in blocks.values():
        for item in items:
            role = getattr(item, "role", "")
            text = _flat(getattr(item, "text", ""))
            chunk_id = str(getattr(item, "chunk_id", ""))
            if not role or not text or not is_spoken_target(role):
                continue
            if text not in found:
                found[text] = (text, glosses.get(chunk_id, ""))
    return found


def build_target_cards(
    episode_dir: Path,
    plan: list[Step],
    translations: dict[str, str] | None = None,
    *,
    lead_sec: float = 0.0,
    window_start: float | None = None,
    window_end: float | None = None,
) -> list[TargetCard]:
    """Карточка только на время произнесения целевой фразы. Пауза и перевод голосом — без текста."""
    glosses = load_translations(episode_dir) if translations is None else translations
    cards: list[TargetCard] = []
    spans = _timeline(episode_dir, plan, lead_sec=lead_sec)
    for step, start, end in spans:
        if step.line is None or not is_spoken_target(step.line.role):
            continue
        if end - start < 0.2:
            continue
        cards.append(
            TargetCard(
                start,
                end,
                step.line.text.strip(),
                glosses.get(step.line.chunk_id, "").strip(),
            )
        )
    if window_start is None:
        return cards
    stop = float("inf") if window_end is None else float(window_end)
    origin = float(window_start)
    clipped: list[TargetCard] = []
    for card in cards:
        if card.end <= origin or card.start >= stop:
            continue
        left = max(card.start, origin) - origin
        right = min(card.end, stop) - origin
        if right - left < 0.2:
            continue
        clipped.append(TargetCard(left, right, card.target, card.translation))
    return clipped


def ass_timestamp(seconds: float) -> str:
    cs_total = max(0, int(round(float(seconds) * 100)))
    hours, rem = divmod(cs_total, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{cs:02d}"


def ass_escape(text: str) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _ass_lines(text: str, width: int) -> str:
    return wrap_subtitle(ass_escape(text), width).replace("\n", r"\N")


def card_font() -> str:
    try:
        from intro_brand import find_serif_font

        name = find_serif_font().name.lower()
    except (RuntimeError, OSError):
        return "Arial"
    families = {
        "georgia.ttf": "Georgia",
        "times.ttf": "Times New Roman",
        "constan.ttf": "Constantia",
        "pala.ttf": "Palatino Linotype",
        "liberationserif-regular.ttf": "Liberation Serif",
        "dejavuserif.ttf": "DejaVu Serif",
    }
    return families.get(name, "Georgia")


def render_ass(cards: list[TargetCard], *, font_name: str | None = None) -> str:
    family = font_name or card_font()
    header = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {PLAY_RES_X}",
            f"PlayResY: {PLAY_RES_Y}",
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            (
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
                "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding"
            ),
            (
                f"Style: Card,{family},54,&H00EAF3F7,&H000000FF,&H64000000,&H80000000,"
                "0,0,0,0,100,100,0,0,1,2,1,5,120,120,0,1"
            ),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )
    lines = [header]
    for card in cards:
        enter, leave = fade_ms(card.end - card.start)
        body = _ass_lines(card.target, CARD_TARGET_WRAP)
        text = rf"{{\fad({enter},{leave})\an5\q2\fs54\b1\c&H008CD7F0&}}{body}"
        if card.translation:
            gloss = _ass_lines(card.translation, CARD_GLOSS_WRAP)
            text += rf"{{\fs32\b0\c&H00EAF3F7&}}\N{gloss}"
        lines.append(
            "Dialogue: 0,"
            f"{ass_timestamp(card.start)},{ass_timestamp(card.end)},"
            f"Card,,0,0,0,,{text}"
        )
    return "\n".join(lines) + "\n"


def ffmpeg_ass_filter(path: Path) -> str:
    """Путь для filtergraph ffmpeg. Двоеточие диска и скобки в имени канала экранируются."""

    def _esc(value: Path) -> str:
        chars: list[str] = []
        for ch in value.resolve().as_posix():
            if ch in {":", "'", ",", ";", "[", "]", "(", ")", "\\"}:
                chars.append("\\")
            chars.append(ch)
        return "".join(chars)

    filt = f"subtitles='{_esc(path)}'"
    fonts = Path(r"C:\Windows\Fonts")
    if not fonts.is_dir():
        fonts = Path("/usr/share/fonts")
    if fonts.is_dir():
        filt += f":fontsdir='{_esc(fonts)}'"
    return filt


def _srt_clock(hours: str, minutes: str, seconds: str, millis: str) -> float:
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000.0


def parse_srt(text: str) -> list[Cue]:
    """Блоки SRT: номер, таймкод, текст. Пустые и битые блоки пропускаются."""
    cues: list[Cue] = []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return cues
    for block in re.split(r"\n\s*\n", normalized):
        raw_lines = block.split("\n")
        time_idx = next((i for i, line in enumerate(raw_lines) if _SRT_TIME.search(line)), None)
        if time_idx is None:
            continue
        match = _SRT_TIME.search(raw_lines[time_idx])
        if match is None:
            continue
        start = _srt_clock(*match.group(1, 2, 3, 4))
        end = _srt_clock(*match.group(5, 6, 7, 8))
        body = "\n".join(line.strip() for line in raw_lines[time_idx + 1 :]).strip()
        if not body or end - start < 0.05:
            continue
        cues.append(Cue(start, end, body))
    return cues


def place_cues(
    cues: list[Cue],
    *,
    lead_sec: float = 0.0,
    window_start: float | None = None,
    window_end: float | None = None,
) -> list[Cue]:
    """Сдвиг на интро и обрезка под окно превью. Время на таймлайне видео."""
    lead = max(0.0, float(lead_sec))
    origin = 0.0 if window_start is None else float(window_start)
    stop = float("inf") if window_end is None else float(window_end)
    placed: list[Cue] = []
    for cue in cues:
        if cue.end <= origin or cue.start >= stop:
            continue
        left = max(cue.start, origin) - origin + lead
        right = min(cue.end, stop) - origin + lead
        if right - left < 0.05:
            continue
        placed.append(Cue(left, right, cue.text))
    return placed


def burn_max_width() -> int:
    """Ширина строки внутри боковых полей и обводки, в пикселях PlayRes."""
    return PLAY_RES_X - BURN_MARGIN_L - BURN_MARGIN_R - BURN_SIDE_PAD


def burn_max_height() -> int:
    """Блок от нижнего поля не должен упираться в верх кадра."""
    return PLAY_RES_Y - BURN_MARGIN_V - 24


def _burn_typeface(size: int):
    from PIL import ImageFont

    from intro_brand import find_serif_font

    return ImageFont.truetype(str(find_serif_font()), size)


def _glyph_width(font, text: str) -> float:
    return float(font.getlength(text))


def _split_wide_word(word: str, font, limit: float) -> list[str]:
    parts: list[str] = []
    buf = ""
    for ch in word:
        trial = f"{buf}{ch}"
        if buf and _glyph_width(font, trial) > limit:
            parts.append(buf)
            buf = ch
        else:
            buf = trial
    if buf:
        parts.append(buf)
    return parts or [word]


def _wrap_line(text: str, font, limit: float) -> list[str]:
    if _glyph_width(font, text) <= limit:
        return [text]
    words = [word for word in text.split(" ") if word]
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else f"{current} {word}"
        if _glyph_width(font, trial) <= limit:
            current = trial
            continue
        if current:
            lines.append(current)
        if _glyph_width(font, word) <= limit:
            current = word
            continue
        pieces = _split_wide_word(word, font, limit)
        lines.extend(pieces[:-1])
        current = pieces[-1]
    if current:
        lines.append(current)
    return lines or [text]


def fit_burn_lines(text: str) -> tuple[list[str], int]:
    """Строки, которые помещаются в кадр. Уже узкие переносы из SRT сохраняются."""
    raw = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    raw = [line for line in raw if line]
    if not raw:
        return [], BURN_FONT_SIZE
    limit = float(burn_max_width())
    height_limit = burn_max_height()
    for size in range(BURN_FONT_SIZE, BURN_MIN_FONT - 1, -1):
        try:
            font = _burn_typeface(size)
        except (OSError, ImportError):
            return _fit_burn_lines_by_count(raw, size), size
        lines: list[str] = []
        for line in raw:
            lines.extend(_wrap_line(line, font, limit))
        too_wide = any(_glyph_width(font, line) > limit + 0.5 for line in lines)
        too_tall = len(lines) * (size + 8) > height_limit
        if not too_wide and not too_tall:
            return lines, size
    try:
        font = _burn_typeface(BURN_MIN_FONT)
    except (OSError, ImportError):
        return _fit_burn_lines_by_count(raw, BURN_MIN_FONT), BURN_MIN_FONT
    forced: list[str] = []
    for line in raw:
        forced.extend(_wrap_line(line, font, limit))
    return forced, BURN_MIN_FONT


def _fit_burn_lines_by_count(raw: list[str], size: int) -> list[str]:
    """Запасной перенос, если файл шрифта недоступен."""
    width = max(12, int(burn_max_width() / (size * 0.48)))
    lines: list[str] = []
    for line in raw:
        if len(line) <= width:
            lines.append(line)
            continue
        words = line.split(" ")
        current = ""
        for word in words:
            trial = word if not current else f"{current} {word}"
            if len(trial) <= width:
                current = trial
                continue
            if current:
                lines.append(current)
            current = word
        if current:
            lines.append(current)
    return lines


def cards_from_cues(episode_dir: Path, cues: list[Cue]) -> list[TargetCard]:
    """Оставляет реплики, чей текст совпадает с целевой фразой сценария. Перевод — вторая строка карточки."""
    phrases = load_target_phrases(episode_dir)
    cards: list[TargetCard] = []
    for cue in cues:
        hit = phrases.get(_flat(cue.text))
        if hit is None:
            continue
        cards.append(TargetCard(cue.start, cue.end, hit[0], hit[1]))
    return cards


def render_burn_ass(cues: list[Cue], *, font_name: str | None = None) -> str:
    """Нижние вшитые субтитры. В ролик не идут: в кадре только карточка целевой фразы."""
    family = font_name or card_font()
    header = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {PLAY_RES_X}",
            f"PlayResY: {PLAY_RES_Y}",
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            (
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
                "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding"
            ),
            (
                f"Style: Burn,{family},{BURN_FONT_SIZE},&H00F4F7F8,&H000000FF,&H00101010,&H64000000,"
                "0,0,0,0,100,100,0,0,1,2,1,2,"
                f"{BURN_MARGIN_L},{BURN_MARGIN_R},{BURN_MARGIN_V},1"
            ),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )
    lines = [header]
    for cue in cues:
        body, size = fit_burn_lines(cue.text)
        text = r"\N".join(ass_escape(line) for line in body if line.strip())
        if not text:
            continue
        prefix = r"{\q2}" if size == BURN_FONT_SIZE else rf"{{\q2\fs{size}}}"
        lines.append(
            "Dialogue: 0,"
            f"{ass_timestamp(cue.start)},{ass_timestamp(cue.end)},"
            f"Burn,,0,0,0,,{prefix}{text}"
        )
    return "\n".join(lines) + "\n"


def write_burn_ass_from_srt(
    episode_dir: Path,
    *,
    lead_sec: float = 0.0,
    window_start: float | None = None,
    window_end: float | None = None,
    dest: Path | None = None,
) -> Path | None:
    """Вшитый ASS из целевых фраз subtitles_bilingual.srt. Файл srt не перезаписывается."""
    srt_path = episode_dir / SRT_NAME
    if not srt_path.is_file() or srt_path.stat().st_size <= 0:
        return None
    cues = place_cues(
        parse_srt(srt_path.read_text(encoding="utf-8-sig")),
        lead_sec=lead_sec,
        window_start=window_start,
        window_end=window_end,
    )
    cards = cards_from_cues(episode_dir, cues)
    path = dest or (episode_dir / BURN_ASS_NAME)
    if not cards:
        path.unlink(missing_ok=True)
        print(f"Вшитые субтитры пропущены: в {srt_path.name} нет целевых фраз сценария.")
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_ass(cards), encoding="utf-8")
    print(f"Вшитые субтитры: {len(cards)} целевых фраз по центру из {srt_path.name} -> {path.name}")
    return path


def write_target_cards(
    episode_dir: Path,
    plan: list[Step],
    translations: dict[str, str] | None = None,
    *,
    lead_sec: float = 0.0,
    window_start: float | None = None,
    window_end: float | None = None,
    dest: Path | None = None,
) -> Path | None:
    cards = build_target_cards(
        episode_dir,
        plan,
        translations,
        lead_sec=lead_sec,
        window_start=window_start,
        window_end=window_end,
    )
    path = dest or (episode_dir / ASS_NAME)
    if not cards:
        path.unlink(missing_ok=True)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_ass(cards), encoding="utf-8")
    print(f"Карточки языка: {len(cards)} фраз по центру -> {path.name}")
    return path


def write_target_cards_from_script(
    episode_dir: Path,
    *,
    lead_sec: float = 0.0,
    window_start: float | None = None,
    window_end: float | None = None,
    dest: Path | None = None,
) -> Path | None:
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
        print(f"Карточки языка пропущены: {exc}")
        return None
    return write_target_cards(
        episode_dir,
        plan,
        lead_sec=lead_sec,
        window_start=window_start,
        window_end=window_end,
        dest=dest,
    )


def burn_subtitles_ass(
    episode_dir: Path,
    *,
    lead_sec: float = 0.0,
    window_start: float | None = None,
    window_end: float | None = None,
    dest: Path | None = None,
) -> Path | None:
    """Слой для вжига: целевые фразы по центру. Готовый srt задаёт тайминг, mp3 — запасной."""
    srt_path = episode_dir / SRT_NAME
    if srt_path.is_file() and srt_path.stat().st_size > 0:
        return write_burn_ass_from_srt(
            episode_dir,
            lead_sec=lead_sec,
            window_start=window_start,
            window_end=window_end,
            dest=dest or (episode_dir / BURN_ASS_NAME),
        )
    if window_start is not None or dest is not None:
        return write_target_cards_from_script(
            episode_dir,
            lead_sec=lead_sec,
            window_start=window_start,
            window_end=window_end,
            dest=dest,
        )
    written = write_from_script(episode_dir, lead_sec=lead_sec)
    if written is None:
        return None
    cards = episode_dir / ASS_NAME
    if cards.is_file() and cards.stat().st_size > 0:
        return cards
    return None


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
    cards_path = write_target_cards(episode_dir, plan, lead_sec=lead_sec)
    shift = f", сдвиг интро {lead_sec:.2f} с" if lead_sec > 0.05 else ""
    cards = f", {cards_path.name}" if cards_path else ""
    print(f"Субтитры: {len(cues)} реплик -> {srt_path.name}, {text_path.name}{shift}{cards}")
    return srt_path, text_path
