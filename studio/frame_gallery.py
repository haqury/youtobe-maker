"""Сетка кадров: миниатюры только после кнопки, без плеера на каждый ролик."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from episode_review import (
    flag_images_batch,
    flagged_stems,
    is_animate_frame,
    load_review,
    save_review,
    stem_from_filename,
    toggle_animate_frame,
    toggle_problem_image,
)
from media_preview import open_in_player, studio_thumb

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def _list_images(images_dir: Path) -> list[Path]:
    if not images_dir.is_dir():
        return []
    return sorted(
        path
        for path in images_dir.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )


@st.fragment
def render_frame_gallery(episode_dir: Path, ep_key: str) -> None:
    images_dir = episode_dir / "images"
    images = _list_images(images_dir)
    show_key = f"show_frames_{ep_key}"
    shown = bool(st.session_state.get(show_key, False))
    label = (
        f"Скрыть кадры ({len(images)})"
        if shown
        else f"Показать кадры ({len(images)})"
    )
    if st.button(label, key=f"toggle_frames_{ep_key}"):
        shown = not shown
        st.session_state[show_key] = shown
    if not images:
        st.caption("Папка images/ пуста — запустите генерацию кадров.")
        return
    if not shown:
        st.caption("Сетка выключена: кадры в браузер не грузятся.")
        return

    review = load_review(episode_dir)
    flagged_stems_now = flagged_stems(review)
    cache = episode_dir / ".studio_thumbs"
    columns = st.columns(min(4, len(images)))
    changed = False
    for index, image_path in enumerate(images):
        name = image_path.name
        stem = stem_from_filename(name)
        is_flagged = stem in flagged_stems_now
        anim_on = is_animate_frame(review, stem)
        status = "⚑ open" if is_flagged else "ok"
        anim_label = "· 🎞️ anim" if anim_on else ""
        with columns[index % len(columns)]:
            with st.container(border=True):
                st.image(str(studio_thumb(image_path, cache)), width="stretch")
                st.caption(f"{name} · {status} {anim_label}".rstrip())
                b_flag, b_anim, b_open = st.columns(3)
                if b_flag.button(
                    "⚑",
                    key=f"img_flag_{ep_key}_{name}",
                    help="Снять пометку" if is_flagged else "Пометить как проблему",
                    use_container_width=True,
                ):
                    review = load_review(episode_dir)
                    toggle_problem_image(review, name)
                    save_review(episode_dir, review)
                    changed = True
                if b_anim.button(
                    "🎞️",
                    key=f"img_anim_{ep_key}_{name}",
                    help="Снять с анимации" if anim_on else "Анимировать",
                    use_container_width=True,
                ):
                    review = load_review(episode_dir)
                    toggle_animate_frame(review, stem)
                    save_review(episode_dir, review)
                    changed = True
                clip = images_dir / f"{stem}.mp4"
                if b_open.button(
                    "▶",
                    key=f"img_open_{ep_key}_{name}",
                    help="Открыть клип или кадр в плеере",
                    use_container_width=True,
                ):
                    target = clip if clip.is_file() else image_path
                    try:
                        open_in_player(target)
                    except OSError as exc:
                        st.warning(str(exc))
    if changed:
        st.rerun(scope="fragment")

    image_names = [path.name for path in images]
    flagged_names = {path.name for path in images if stem_from_filename(path.name) in flagged_stems_now}
    with st.expander("Пометить несколько кадров одной проблемой"):
        default_pick = sorted(flagged_names) if flagged_names else image_names[:1]
        with st.form(key=f"bulk_form_{ep_key}", clear_on_submit=False):
            bulk_pick = st.multiselect("Кадры", image_names, default=default_pick)
            bulk_note = st.text_area("Комментарий для PROMPT при регенерации", height=80)
            submitted = st.form_submit_button("Применить")
        if submitted and bulk_pick:
            review = load_review(episode_dir)
            flag_images_batch(review, bulk_pick, bulk_note)
            save_review(episode_dir, review)
            st.rerun(scope="fragment")

    thumb = episode_dir / "thumbnail.jpg"
    if thumb.is_file():
        st.markdown("**Обложка**")
        st.image(str(studio_thumb(thumb, cache)), width=360)
