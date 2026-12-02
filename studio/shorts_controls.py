"""Формы Shorts: дефолты канала и плейлиста, карточка эпизода."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from media_preview import render_local_media

from shorts_promo import (
    OUTRO_FILE_NAME,
    SHORT_NAME,
    load_episode_shorts,
    render_inputs,
    resolve_defaults,
    save_defaults_file,
    save_episode_shorts,
    shown_defaults,
)


def _form_values(prefix: str, current: dict) -> dict[str, object]:
    return {
        "default_atmosphere_text": st.session_state.get(f"{prefix}_atmo", ""),
        "default_target_phrase": st.session_state.get(f"{prefix}_phrase", ""),
        "default_native_translation": st.session_state.get(f"{prefix}_trans", ""),
        "outro_voice_text": st.session_state.get(f"{prefix}_outro", ""),
        "slide_sec": float(st.session_state.get(f"{prefix}_slide", 2.5)),
        "crossfade_sec": float(st.session_state.get(f"{prefix}_fade", 0.6)),
        "font_size": int(st.session_state.get(f"{prefix}_font", 52)),
        "target_font_size": int(st.session_state.get(f"{prefix}_target_font", 72)),
        "subtitle_y_ratio": float(st.session_state.get(f"{prefix}_y", 56)) / 100.0,
        "ambient_volume": float(st.session_state.get(f"{prefix}_amb", 10)) / 100.0,
    }


def render_shorts_defaults_editor(folder: Path, key_prefix: str, *, heading: str) -> None:
    """Тексты и рендер Shorts для канала или одного плейлиста."""
    current = shown_defaults(folder)
    st.markdown(f"**{heading}**")
    st.caption("Только этот плейлист. Новый эпизод серии получает эти тексты при создании.")
    fields = {
        f"{key_prefix}_atmo": str(current.get("default_atmosphere_text") or ""),
        f"{key_prefix}_phrase": str(current.get("default_target_phrase") or ""),
        f"{key_prefix}_trans": str(current.get("default_native_translation") or ""),
        f"{key_prefix}_outro": str(current.get("outro_voice_text") or ""),
        f"{key_prefix}_slide": float(current.get("slide_sec") or 2.5),
        f"{key_prefix}_fade": float(current.get("crossfade_sec") or 0.6),
        f"{key_prefix}_font": int(current.get("font_size") or 52),
        f"{key_prefix}_target_font": int(current.get("target_font_size") or 72),
        f"{key_prefix}_y": int(round(float(current.get("subtitle_y_ratio") or 0.56) * 100)),
        f"{key_prefix}_amb": int(round(float(current.get("ambient_volume") or 0.1) * 100)),
    }
    for key, value in fields.items():
        if key not in st.session_state:
            st.session_state[key] = value
    st.text_area("Атмосфера для сна (родной язык)", key=f"{key_prefix}_atmo", height=80)
    c1, c2 = st.columns(2)
    with c1:
        st.text_area("Фраза на изучаемом языке", key=f"{key_prefix}_phrase", height=68)
    with c2:
        st.text_area("Перевод фразы (родной язык)", key=f"{key_prefix}_trans", height=68)
    st.text_area(
        "Текст аутро",
        key=f"{key_prefix}_outro",
        height=80,
        help="Озвучивается голосом родного языка и кэшируется. Если лежит готовый mp3, ролик берёт его.",
    )
    outro = folder / OUTRO_FILE_NAME
    if outro.is_file():
        render_local_media(outro, key=f"{key_prefix}_outro_play", kind="audio")
    uploaded = st.file_uploader("Готовое аутро (mp3), необязательно", type=["mp3"], key=f"{key_prefix}_outro_file")
    r1, r2, r3 = st.columns(3)
    with r1:
        st.number_input("Слайд, сек (0 = само)", min_value=0.0, max_value=8.0, step=0.1, key=f"{key_prefix}_slide")
    with r2:
        st.number_input("Crossfade, сек", min_value=0.15, max_value=1.5, step=0.05, key=f"{key_prefix}_fade")
    with r3:
        st.number_input("Фон, %", min_value=2, max_value=30, step=1, key=f"{key_prefix}_amb")
    f1, f2, f3 = st.columns(3)
    with f1:
        st.number_input("Шрифт, px", min_value=28, max_value=84, step=1, key=f"{key_prefix}_font")
    with f2:
        st.number_input("Фраза, px", min_value=36, max_value=110, step=1, key=f"{key_prefix}_target_font")
    with f3:
        st.number_input(
            "Субтитры, % высоты",
            min_value=34,
            max_value=68,
            step=1,
            key=f"{key_prefix}_y",
            help="Центр блока текста. Нижние 20% экрана остаются свободными под интерфейс Shorts.",
        )
    if st.button("Сохранить дефолты Shorts", key=f"{key_prefix}_save"):
        if uploaded is not None:
            outro.write_bytes(uploaded.getvalue())
        save_defaults_file(folder, _form_values(key_prefix, current))
        st.success("Сохранено: shorts_defaults.json")


def render_episode_shorts(episode_dir: Path, ep_key: str, launch_job) -> None:
    """Тексты этого выпуска и кнопка сборки short_promo.mp4."""
    defaults = resolve_defaults(episode_dir)
    saved = load_episode_shorts(episode_dir)
    visual, texts = render_inputs(episode_dir)
    keys = {
        f"short_atmo_{ep_key}": texts["atmosphere_text"],
        f"short_phrase_{ep_key}": texts["target_phrase"],
        f"short_trans_{ep_key}": texts["native_translation"],
        f"short_outro_on_{ep_key}": bool(saved.get("use_playlist_outro", True)),
        f"short_outro_{ep_key}": str(saved.get("outro_voice_text") or defaults.get("outro_voice_text") or ""),
    }
    for key, value in keys.items():
        if key not in st.session_state:
            st.session_state[key] = value
    st.caption(
        "Вертикальное видео 1080×1920 из всех кадров этого эпизода. "
        "Голос — те же дикторы, что у длинного выпуска. Длинная сборка не меняется."
    )
    st.text_area("1. Атмосфера (родной язык)", key=f"short_atmo_{ep_key}", height=80)
    c1, c2 = st.columns(2)
    with c1:
        st.text_area("2. Фраза (изучаемый язык)", key=f"short_phrase_{ep_key}", height=68)
    with c2:
        st.text_area("3. Перевод (родной язык)", key=f"short_trans_{ep_key}", height=68)
    use_default = st.checkbox(
        "Аутро плейлиста",
        key=f"short_outro_on_{ep_key}",
        help="Снять галочку, чтобы озвучить свой текст аутро только для этого эпизода.",
    )
    if not use_default:
        st.text_area("Своё аутро", key=f"short_outro_{ep_key}", height=80)
    else:
        st.caption(str(defaults.get("outro_voice_text") or ""))
    shorts = {
        "atmosphere_text": str(st.session_state.get(f"short_atmo_{ep_key}") or "").strip(),
        "target_phrase": str(st.session_state.get(f"short_phrase_{ep_key}") or "").strip(),
        "native_translation": str(st.session_state.get(f"short_trans_{ep_key}") or "").strip(),
        "use_playlist_outro": bool(use_default),
        "outro_voice_text": "" if use_default else str(st.session_state.get(f"short_outro_{ep_key}") or "").strip(),
        "slide_sec": visual["slide_sec"],
        "crossfade_sec": visual["crossfade_sec"],
        "font_size": visual["font_size"],
        "target_font_size": visual["target_font_size"],
        "subtitle_y_ratio": visual["subtitle_y_ratio"],
        "ambient_volume": visual["ambient_volume"],
    }
    if st.button("Сгенерировать Short", type="primary", key=f"short_go_{ep_key}"):
        save_episode_shorts(episode_dir, shorts)
        launch_job("build_video", episode_dir, "shorts_promo.py")
    promo = episode_dir / SHORT_NAME
    if promo.is_file():
        render_local_media(promo, key=f"short_promo_{ep_key}", kind="video")
