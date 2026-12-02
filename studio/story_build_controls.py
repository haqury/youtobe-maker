"""Блок 4 — сюжет: оживление + сборка видео/звука (вся ночь)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import streamlit as st


def _before_video_job(episode_dir: Path, ep_key: str, persist_config, channel_slug, channel_dir) -> None:
    from studio.animation_session import persist_animation_from_session
    from studio_ai import load_episode_config
    from tail_controls import save_tail_fields

    if persist_animation_from_session(episode_dir, ep_key):
        st.toast("Настройки оживления сохранены в review.json")
    save_tail_fields(episode_dir, channel_slug, ep_key)
    epi = load_episode_config(episode_dir, channel_slug, channel_dir)
    persist_config(episode_dir, ep_key, epi)


def render_story_build_block(
    episode_dir: Path,
    ep_key: str,
    *,
    launch_job,
    persist_config,
    channel_slug: str,
    channel_dir: Path,
    render_animation: Callable[..., None] | None = None,
    frame_stem_options: list[str] | None = None,
) -> bool:
    from long_build_stages import story_mux_ready, story_with_audio_path, video_stage_ready
    from studio.long_build_controls import _can_stage_long, _render_stage_previews

    from studio_ai import load_episode_config
    from tail_controls import render_video_ambient_choice

    render_video_ambient_choice(
        ep_key,
        load_episode_config(episode_dir, channel_slug, channel_dir),
    )

    if not _can_stage_long(episode_dir):
        st.warning("Нет voiceover.mp3 или эпизод не подходит для длинной FFmpeg-сборки.")
        if render_animation is not None and frame_stem_options is not None:
            render_animation(
                episode_dir,
                ep_key,
                frame_stem_options,
                channel_slug=channel_slug,
                channel_dir=channel_dir,
            )
        return False

    from isekai_video import inspect_long_episode

    try:
        plan = inspect_long_episode(episode_dir)
    except (FileNotFoundError, RuntimeError, OSError):
        plan = None

    if plan is None:
        st.caption("Короткий выпуск без PLAYLIST.")
        if st.button("🎞️ Собрать видео (короткий)", key=f"story_short_{ep_key}", use_container_width=True):
            from animation_settings import load_episode_animation, resolve_video_build_script
            from studio_ai import load_episode_config

            script = resolve_video_build_script(load_episode_animation(episode_dir))
            epi = load_episode_config(episode_dir, channel_slug, channel_dir)
            persist_config(episode_dir, ep_key, epi)
            launch_job("build_video", episode_dir, script)
        if render_animation is not None and frame_stem_options is not None:
            render_animation(
                episode_dir,
                ep_key,
                frame_stem_options,
                channel_slug=channel_slug,
                channel_dir=channel_dir,
            )
        return False

    st.markdown("**Сюжет (вся озвучка) → final_video.mp4**")
    st.caption(
        f"Длина речи **≈{plan.duration / 60:.1f} мин**. Фон под голос — выбор выше. "
        "Хвост после речи в ролик не добавляется. "
        "Интро — на **①** (если включено). **①** картинка, **②** voiceover и фон → `final_video.mp4`."
    )
    from studio_ai import load_episode_config
    from tail_controls import render_picture_timing_controls

    render_picture_timing_controls(
        episode_dir,
        ep_key,
        load_episode_config(episode_dir, channel_slug, channel_dir),
    )

    v_ok = video_stage_ready(episode_dir)
    s_ok = story_mux_ready(episode_dir)
    c1, c2 = st.columns(2)
    with c1:
        st.caption("✅ Видео сюжета" if v_ok else "⬜ Видео сюжета")
        if st.button("① Видео по сюжету", key=f"story_vid_{ep_key}", use_container_width=True):
            _before_video_job(episode_dir, ep_key, persist_config, channel_slug, channel_dir)
            launch_job("build_video", episode_dir, "build_sleep_video.py", "--stage", "video")
    with c2:
        st.caption("✅ Со звуком" if s_ok else "⬜ Со звуком")
        if st.button(
            "② Собрать final_video",
            key=f"story_mux_{ep_key}",
            use_container_width=True,
            disabled=not v_ok,
        ):
            _before_video_job(episode_dir, ep_key, persist_config, channel_slug, channel_dir)
            launch_job("build_video", episode_dir, "build_sleep_video.py", "--stage", "story_mux")

    from media_preview import render_local_media

    final = episode_dir / "final_video.mp4"
    if final.is_file():
        st.caption("Финал на диске. В страницу не встраивается.")
        render_local_media(final, key=f"story_final_{ep_key}", kind="video")
    elif s_ok:
        prev = story_with_audio_path(episode_dir)
        st.caption("Сборка со звуком на диске.")
        render_local_media(prev, key=f"story_prev_{ep_key}", kind="video")
    elif v_ok:
        _render_stage_previews(episode_dir, ep_key, key_ns="story_vid", show_video=True)

    if render_animation is not None and frame_stem_options is not None:
        render_animation(
            episode_dir,
            ep_key,
            frame_stem_options,
            channel_slug=channel_slug,
            channel_dir=channel_dir,
        )
    return True