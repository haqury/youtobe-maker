"""Медиа в студии: не вшивать большие файлы в страницу Streamlit."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import streamlit as st

# Длинная озвучка и собранные ролики в страницу не встраиваются.
INLINE_MEDIA_MAX_BYTES = 8 * 1024 * 1024


def human_size(num_bytes: int) -> str:
    if num_bytes >= 1024**3:
        return f"{num_bytes / 1024**3:.1f} ГБ"
    if num_bytes >= 1024**2:
        return f"{num_bytes / 1024**2:.1f} МБ"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} КБ"
    return f"{num_bytes} Б"


def open_in_player(path: Path) -> None:
    target = str(path.resolve())
    if sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]
        return
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def studio_thumb(src: Path, cache_dir: Path) -> Path:
    """Маленький JPEG для сетки. Повторный показ берёт файл с диска."""
    dest = cache_dir / f"{src.name}.jpg"
    try:
        src_stat = src.stat()
    except OSError:
        return src
    try:
        if dest.is_file() and dest.stat().st_mtime_ns >= src_stat.st_mtime_ns and dest.stat().st_size > 0:
            return dest
    except OSError:
        pass
    try:
        from PIL import Image

        dest.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((480, 270))
            rgb.save(dest, format="JPEG", quality=68)
        return dest
    except (OSError, ValueError):
        return src


def render_local_media(path: Path, *, key: str, kind: str) -> None:
    """Кнопка системного плеера. В страницу — только файл до 8 МБ и только по запросу."""
    if not path.is_file():
        st.caption(f"Нет файла `{path.name}`")
        return
    try:
        size = path.stat().st_size
    except OSError:
        st.caption(f"`{path.name}` — не удалось прочитать размер")
        return
    small = size <= INLINE_MEDIA_MAX_BYTES
    st.caption(f"`{path.name}` · {human_size(size)}")
    if not small:
        st.caption(str(path.resolve()))
    inline_key = f"inline_media_{key}"
    open_col, inline_col = st.columns(2)
    if open_col.button("▶ В плеере", key=f"open_media_{key}", use_container_width=True):
        try:
            open_in_player(path)
        except OSError as exc:
            st.warning(str(exc))
    if small:
        shown = bool(st.session_state.get(inline_key, False))
        if inline_col.button(
            "Скрыть" if shown else "На странице",
            key=f"inline_btn_{key}",
            use_container_width=True,
        ):
            st.session_state[inline_key] = not shown
            shown = not shown
        if shown:
            if kind == "audio":
                st.audio(str(path))
            else:
                st.video(str(path))
    else:
        inline_col.caption("в страницу не встраивается")
