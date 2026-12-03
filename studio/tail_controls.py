"""Блок настроек эмбиент-хвоста в Streamlit."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from episode_timing import DEFAULT_DIM_MIN_BRIGHTNESS, describe_fps_schedule
from ambient_tail import (
    describe_tail,
    list_ambient_tracks,
    probe_duration,
    track_label,
)
from studio_ai import load_episode_config, save_episode_config

ROOT = Path(__file__).resolve().parent.parent

PRESET_OPTIONS = ("none", "180", "480", "600", "custom")
PRESET_LABELS = {
    "none": "Без хвоста",
    "180": "3 часа (180 мин)",
    "480": "8 часов (480 мин)",
    "600": "10 часов (600 мин)",
    "custom": "Своё значение",
}


def preset_code(minutes: float) -> str:
    if minutes <= 0:
        return "none"
    for code, value in (("180", 180.0), ("480", 480.0), ("600", 600.0)):
        if abs(minutes - value) < 0.51:
            return code
    return "custom"


def _fps_fields(ep_key: str, epi_cfg: dict) -> dict:
    start_key = f"ep_fps_start_{ep_key}"
    if start_key not in st.session_state:
        return {
            "fps_start": int(epi_cfg.get("fps_start", 24) or 24),
            "fps_end": int(epi_cfg.get("fps_end", 2) or 2),
            "fps_interval_min": float(epi_cfg.get("fps_interval_min", 30) or 30),
            "fps_first_step_min": float(
                epi_cfg.get("fps_first_step_min", epi_cfg.get("fps_interval_min", 30)) or 30
            ),
        }
    every = float(st.session_state.get(f"ep_fps_every_{ep_key}", 30))
    return {
        "fps_start": int(st.session_state.get(start_key, 24)),
        "fps_end": int(st.session_state.get(f"ep_fps_end_{ep_key}", 2)),
        "fps_interval_min": every,
        "fps_first_step_min": float(st.session_state.get(f"ep_fps_first_{ep_key}", every)),
    }


def _seed_widget(key: str, default):
    """Значение виджета только в session state: вместе с value= Streamlit пишет предупреждение."""
    if key not in st.session_state:
        st.session_state[key] = default


def sync_tail_session_from_disk(ep_key: str, epi_cfg: dict) -> None:
    """Подставить настройки хвоста с диска в session (блок 4 читает их до отрисовки блока 5)."""
    token = f"ep_tail_synced_{ep_key}"
    if st.session_state.get(token):
        return
    minutes = float(epi_cfg.get("target_total_minutes", 600) or 0)
    st.session_state[f"ep_tail_on_{ep_key}"] = bool(epi_cfg.get("ambient_tail_enabled", False))
    st.session_state[f"ep_tail_preset_{ep_key}"] = preset_code(minutes)
    st.session_state[f"ep_tail_min_{ep_key}"] = minutes
    st.session_state[f"ep_tail_cat_{ep_key}"] = str(epi_cfg.get("ambient_category") or "mix")
    picked, layers = _stored_ambient_pick(epi_cfg)
    st.session_state[f"ep_amb_cats_{ep_key}"] = picked
    st.session_state[f"ep_amb_layers_{ep_key}"] = layers
    st.session_state[f"ep_tail_vol_{ep_key}"] = int(
        round(float(epi_cfg.get("ambient_volume", 0.12) or 0.12) * 100)
    )
    st.session_state[f"ep_fps_start_{ep_key}"] = int(epi_cfg.get("fps_start", 24) or 24)
    st.session_state[f"ep_fps_end_{ep_key}"] = int(epi_cfg.get("fps_end", 2) or 2)
    st.session_state[f"ep_fps_every_{ep_key}"] = float(epi_cfg.get("fps_interval_min", 30) or 30)
    st.session_state[f"ep_fps_first_{ep_key}"] = float(
        epi_cfg.get("fps_first_step_min", epi_cfg.get("fps_interval_min", 30)) or 30
    )
    st.session_state[f"ep_dim_speech_{ep_key}"] = bool(epi_cfg.get("dim_during_speech", True))
    st.session_state[f"ep_dim_floor_{ep_key}"] = int(
        round(float(epi_cfg.get("dim_min_brightness", DEFAULT_DIM_MIN_BRIGHTNESS) or DEFAULT_DIM_MIN_BRIGHTNESS) * 100)
    )
    st.session_state[f"ep_dim_start_{ep_key}"] = float(epi_cfg.get("dim_start_minutes", 37.5) or 37.5)
    st.session_state[f"ep_dim_fade_{ep_key}"] = float(epi_cfg.get("dim_fade_sec", 90) or 90)
    st.session_state[token] = True


def _stored_ambient_pick(epi_cfg: dict) -> tuple[list[str], int]:
    files = list_ambient_tracks()
    known = set(files)
    raw_tracks = epi_cfg.get("ambient_tracks")
    picked: list[str] = []
    if isinstance(raw_tracks, list) and any(str(item).strip() for item in raw_tracks):
        picked = [name.replace("\\", "/") for name in raw_tracks if str(name).replace("\\", "/") in known]
    else:
        raw = epi_cfg.get("ambient_categories")
        folders = [str(name) for name in raw if str(name).strip()] if isinstance(raw, list) else []
        stored = str(epi_cfg.get("ambient_category") or "mix")
        if folders:
            picked = [name for name in files if name.split("/", 1)[0] in folders]
        elif stored == "none":
            picked = []
        elif stored == "mix":
            picked = list(files)
        else:
            picked = [name for name in files if name == stored or name.startswith(stored + "/")]
    try:
        layers = int(epi_cfg.get("ambient_layers") or 1)
    except (TypeError, ValueError):
        layers = 1
    layers = max(1, min(layers, len(picked) or 1))
    return picked, layers


def _ambient_from_session(ep_key: str, epi_cfg: dict) -> tuple[str, float, list[str], int]:
    """Выбранные файлы, сколько звучат сразу, и громкость. Виджеты блока 4."""
    stored_pct = int(round(float(epi_cfg.get("ambient_volume", 0.12) or 0.12) * 100))
    percent = int(st.session_state.get(f"ep_tail_vol_{ep_key}", stored_pct))
    volume = max(0.05, min(0.30, percent / 100.0))
    known = set(list_ambient_tracks())
    cats_key = f"ep_amb_cats_{ep_key}"
    layers_key = f"ep_amb_layers_{ep_key}"
    stored_pick, stored_layers = _stored_ambient_pick(epi_cfg)
    if cats_key in st.session_state:
        picked = [name.replace("\\", "/") for name in st.session_state.get(cats_key) or [] if str(name).replace("\\", "/") in known]
        try:
            layers = int(st.session_state.get(layers_key, stored_layers) or 1)
        except (TypeError, ValueError):
            layers = 1
    else:
        picked = stored_pick
        layers = stored_layers
    layers = max(1, min(layers, len(picked) or 1))
    if not picked:
        category = "none"
    elif len(picked) == 1:
        category = picked[0]
    else:
        category = "mix"
    return category, volume, picked, layers


def tail_fields_from_session(ep_key: str, epi_cfg: dict) -> dict:
    category, volume, picked, layers = _ambient_from_session(ep_key, epi_cfg)
    enabled_key = f"ep_tail_on_{ep_key}"
    picture = {
        "ambient_category": category,
        "ambient_categories": [],
        "ambient_tracks": picked,
        "ambient_layers": layers,
        "ambient_volume": volume,
        "dim_during_speech": bool(st.session_state.get(
            f"ep_dim_speech_{ep_key}",
            epi_cfg.get("dim_during_speech", True),
        )),
        "dim_min_brightness": max(
            0.05,
            min(
                1.0,
                int(st.session_state.get(
                    f"ep_dim_floor_{ep_key}",
                    round(float(epi_cfg.get("dim_min_brightness", DEFAULT_DIM_MIN_BRIGHTNESS) or DEFAULT_DIM_MIN_BRIGHTNESS) * 100),
                )) / 100.0,
            ),
        ),
        "dim_start_minutes": float(st.session_state.get(
            f"ep_dim_start_{ep_key}",
            epi_cfg.get("dim_start_minutes", 37.5) or 37.5,
        )),
        "dim_fade_sec": float(st.session_state.get(
            f"ep_dim_fade_{ep_key}",
            epi_cfg.get("dim_fade_sec", 90) or 90,
        )),
        **_fps_fields(ep_key, epi_cfg),
    }
    if enabled_key not in st.session_state:
        return {
            "ambient_tail_enabled": bool(epi_cfg.get("ambient_tail_enabled", False)),
            "target_total_minutes": float(epi_cfg.get("target_total_minutes", 600) or 0),
            **picture,
        }
    choice = str(st.session_state.get(f"ep_tail_preset_{ep_key}", "600"))
    minutes = float(st.session_state.get(f"ep_tail_min_{ep_key}", 600) or 0)
    if choice == "none":
        minutes = 0.0
    enabled = bool(st.session_state[enabled_key]) and choice != "none" and minutes > 0
    return {
        "ambient_tail_enabled": enabled,
        "target_total_minutes": minutes,
        **picture,
    }


def save_tail_fields(episode_dir: Path, channel_slug: str, ep_key: str) -> None:
    channel_dir = ROOT / "channels" / channel_slug
    cfg = load_episode_config(episode_dir, channel_slug, channel_dir)
    cfg.update(tail_fields_from_session(ep_key, cfg))
    save_episode_config(episode_dir, cfg)


def _voice_seconds(episode_dir: Path, ep_key: str) -> float | None:
    voice = episode_dir / "voiceover.mp3"
    if not voice.is_file():
        return None
    token = f"{voice.stat().st_mtime_ns}:{voice.stat().st_size}"
    token_key = f"ep_voice_tok_{ep_key}"
    cache_key = f"ep_voice_dur_{ep_key}"
    if st.session_state.get(token_key) != token:
        st.session_state[cache_key] = probe_duration(voice)
        st.session_state[token_key] = token
    duration = float(st.session_state.get(cache_key) or 0)
    return duration if duration > 0 else None


def render_video_ambient_choice(ep_key: str, epi_cfg: dict) -> None:
    """Несколько фонов под голос. Число «одновременно» — сколько звучат вместе, остальные сменяют их."""
    st.markdown("**Фон под голос**")
    files = list_ambient_tracks()
    picked, layers = _stored_ambient_pick(epi_cfg)
    cats_key = f"ep_amb_cats_{ep_key}"
    layers_key = f"ep_amb_layers_{ep_key}"
    vol_key = f"ep_tail_vol_{ep_key}"
    stored_now = list(st.session_state.get(cats_key) or [])
    if cats_key not in st.session_state or any(str(item).replace("\\", "/") not in files for item in stored_now):
        st.session_state[cats_key] = picked
    if vol_key not in st.session_state:
        st.session_state[vol_key] = int(round(float(epi_cfg.get("ambient_volume", 0.12) or 0.12) * 100))
    current = [name for name in st.session_state.get(cats_key) or [] if name in files]
    limit = max(1, len(current))
    if layers_key not in st.session_state:
        st.session_state[layers_key] = min(layers, limit)
    else:
        st.session_state[layers_key] = max(1, min(int(st.session_state[layers_key] or 1), limit))
    st.multiselect(
        "Звуки в видео",
        files,
        format_func=track_label,
        key=cats_key,
        help="Каждый файл из библиотеки и вложенных папок. Можно несколько. Пустой список — только озвучка.",
        placeholder="Без фона",
    )
    current = [name for name in st.session_state.get(cats_key) or [] if name in files]
    limit = max(1, len(current))
    st.session_state[layers_key] = max(1, min(int(st.session_state.get(layers_key) or 1), limit))
    count_col, vol_col = st.columns(2)
    with count_col:
        st.number_input(
            "Одновременно",
            min_value=1,
            max_value=limit,
            step=1,
            key=layers_key,
            disabled=len(current) <= 1,
            help="Сколько разных звуков играть вместе. Остальные подключаются следующими случайными наборами.",
        )
    with vol_col:
        st.slider(
            "Громкость, %",
            min_value=5,
            max_value=30,
            step=1,
            key=vol_key,
            help="Общая громкость фона под речь. Несколько звуков делят её между собой.",
        )


def render_picture_timing_controls(episode_dir: Path, ep_key: str, epi_cfg: dict) -> None:
    """Частота кадров и затемнение — для сборки сюжета в блоке 4."""
    st.markdown("**Затемнение картинки**")
    speech_key = f"ep_dim_speech_{ep_key}"
    floor_key = f"ep_dim_floor_{ep_key}"
    dim_start_key = f"ep_dim_start_{ep_key}"
    dim_fade_key = f"ep_dim_fade_{ep_key}"
    fps_start_key = f"ep_fps_start_{ep_key}"
    fps_end_key = f"ep_fps_end_{ep_key}"
    fps_first_key = f"ep_fps_first_{ep_key}"
    fps_every_key = f"ep_fps_every_{ep_key}"
    _seed_widget(speech_key, bool(epi_cfg.get("dim_during_speech", True)))
    _seed_widget(
        floor_key,
        int(
            round(
                float(epi_cfg.get("dim_min_brightness", DEFAULT_DIM_MIN_BRIGHTNESS) or DEFAULT_DIM_MIN_BRIGHTNESS)
                * 100
            )
        ),
    )
    _seed_widget(dim_start_key, float(epi_cfg.get("dim_start_minutes", 37.5) or 37.5))
    _seed_widget(dim_fade_key, float(epi_cfg.get("dim_fade_sec", 90) or 90))
    _seed_widget(fps_start_key, int(epi_cfg.get("fps_start", 24) or 24))
    _seed_widget(fps_end_key, int(epi_cfg.get("fps_end", 2) or 2))
    _seed_widget(
        fps_first_key,
        float(epi_cfg.get("fps_first_step_min", epi_cfg.get("fps_interval_min", 30)) or 30),
    )
    _seed_widget(fps_every_key, float(epi_cfg.get("fps_interval_min", 30) or 30))
    st.checkbox(
        "Темнеть во время речи (с минуты ниже)",
        key=speech_key,
        help="Выключи, если картинка должна оставаться яркой всю озвучку.",
    )
    d1, d2, d3 = st.columns(3)
    with d1:
        st.slider(
            "Мин. яркость, %",
            min_value=5,
            max_value=80,
            step=1,
            key=floor_key,
            help="Нижний уровень яркости после fade. По умолчанию 50%.",
        )
    with d2:
        st.number_input(
            "Старт затемнения, мин",
            min_value=0.0,
            max_value=240.0,
            step=2.5,
            key=dim_start_key,
        )
    with d3:
        st.number_input(
            "Длительность fade, с",
            min_value=15.0,
            max_value=600.0,
            step=5.0,
            key=dim_fade_key,
        )
    st.markdown("**Частота кадров**")
    fps1, fps2, fps3, fps4 = st.columns(4)
    with fps1:
        st.number_input(
            "Начальный FPS",
            min_value=1,
            max_value=30,
            step=1,
            key=fps_start_key,
            help="Первый отрезок ролика, обычно 24.",
        )
    with fps2:
        st.number_input(
            "Конечный FPS",
            min_value=1,
            max_value=30,
            step=1,
            key=fps_end_key,
            help="К этому значению fps падает ступеньками.",
        )
    with fps3:
        st.number_input(
            "Первый шаг, мин",
            min_value=0.0,
            max_value=720.0,
            step=5.0,
            key=fps_first_key,
            help="До этой минуты fps остаётся начальным. 0 — как периодичность ниже.",
        )
    with fps4:
        st.number_input(
            "Далее каждые, мин",
            min_value=5.0,
            max_value=180.0,
            step=5.0,
            key=fps_every_key,
            help="После первого шага fps снижается на одну ступень раз в столько минут.",
        )
    fields = tail_fields_from_session(ep_key, epi_cfg)
    voice_sec = _voice_seconds(episode_dir, ep_key)
    schedule_sec = voice_sec if voice_sec else (
        float(epi_cfg.get("target_min_minutes", 15) or 15)
        + float(epi_cfg.get("target_max_minutes", 20) or 20)
    ) / 2.0 * 60.0
    st.caption(
        describe_fps_schedule(
            schedule_sec,
            int(fields["fps_start"]),
            int(fields["fps_end"]),
            float(fields["fps_interval_min"]),
            float(fields["fps_first_step_min"]),
        )
    )
    floor_pct = int(round(float(fields["dim_min_brightness"]) * 100))
    when = (
        f"с {fields['dim_start_minutes']} мин"
        if fields["dim_during_speech"]
        else "выключено на время речи"
    )
    st.caption(f"Затемнение сюжета: до **{floor_pct}%** яркости, {when}.")


def render_ambient_tail_controls(episode_dir: Path, channel_slug: str, ep_key: str) -> None:
    channel_dir = ROOT / "channels" / channel_slug
    epi_cfg = load_episode_config(episode_dir, channel_slug, channel_dir)
    st.markdown("**Эмбиент-хвост после речи**")
    tail_on_key = f"ep_tail_on_{ep_key}"
    _seed_widget(tail_on_key, bool(epi_cfg.get("ambient_tail_enabled", False)))
    enabled = st.checkbox(
        "Добавлять эмбиент-хвост после речи",
        key=tail_on_key,
        help="Длинный кусок после конца речи. В final_video он не попадает. Звук под голос выбирается в блоке 4.",
    )
    stored_minutes = float(epi_cfg.get("target_total_minutes", 600) or 0)
    preset_key = f"ep_tail_preset_{ep_key}"
    if preset_key not in st.session_state:
        st.session_state[preset_key] = preset_code(stored_minutes)
    choice = st.selectbox(
        "Общая длительность видео",
        PRESET_OPTIONS,
        format_func=lambda code: PRESET_LABELS[code],
        key=preset_key,
        disabled=not enabled,
    )
    min_key = f"ep_tail_min_{ep_key}"
    if choice == "custom":
        if min_key not in st.session_state:
            st.session_state[min_key] = stored_minutes if stored_minutes > 0 else 600.0
    elif choice == "none":
        st.session_state[min_key] = 0.0
    else:
        st.session_state[min_key] = float(choice)
    st.number_input(
        "Общая целевая длительность видео (мин)",
        min_value=0.0,
        max_value=720.0,
        step=10.0,
        key=min_key,
        disabled=not enabled or choice != "custom",
        help="Считается всё видео: речь плюс хвост. По умолчанию 600 минут.",
    )
    _category, volume, picked, layers = _ambient_from_session(ep_key, epi_cfg)
    if picked:
        names = ", ".join(track_label(name) for name in picked)
        sound = f"{names}; одновременно {layers}"
    else:
        sound = "без фона"
    st.caption(
        f"Фон под голос в видео: {sound}, {int(round(volume * 100))}%. Выбор в блоке 4."
    )
    fields = tail_fields_from_session(ep_key, epi_cfg)
    estimate = (
        float(epi_cfg["target_min_minutes"]) + float(epi_cfg["target_max_minutes"])
    ) / 2.0 * 60.0
    st.caption(
        describe_tail(
            _voice_seconds(episode_dir, ep_key),
            enabled=bool(fields["ambient_tail_enabled"]),
            target_minutes=float(fields["target_total_minutes"]),
            estimated_voice_sec=estimate,
        )
    )
    st.caption("Частота кадров и затемнение — в блоке 4. Хвост в final_video не клеится.")
