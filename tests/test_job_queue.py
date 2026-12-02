"""Очередь задач и признак настоящего конца сборки."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import job_manager  # noqa: E402


class _Alive:
    def __init__(self, *args, **kwargs):
        self.pid = 4242
        self.returncode = None
        self.args = args

    def poll(self):
        return None

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired("job", timeout or 1)

    def kill(self):
        self.returncode = -9


def test_stage_line_is_not_the_end(tmp_path: Path) -> None:
    log = tmp_path / "job.log"
    log.write_text("Готово: этап video (сюжет) — D:/video_all.mp4\n", encoding="utf-8")
    assert job_manager._log_indicates_success(log) is False


def test_entrypoint_line_is_the_end(tmp_path: Path) -> None:
    log = tmp_path / "job.log"
    log.write_text(
        "Готово: этап video (сюжет) — D:/video_all.mp4\nГотово: D:/final_video.mp4\n",
        encoding="utf-8",
    )
    assert job_manager._log_indicates_success(log) is True


def test_second_job_waits_in_queue(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(job_manager, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(job_manager, "HISTORY_PATH", tmp_path / "jobs_history.json")
    monkeypatch.setattr(job_manager, "_tail_log_loop", lambda *args, **kwargs: None)
    monkeypatch.setattr(job_manager.subprocess, "Popen", _Alive)
    episode = tmp_path / "episode"
    first = job_manager.start_job("build_video", episode, ["python", "-c", "a"])
    second = job_manager.start_job("build_video", episode, ["python", "-c", "b"])
    rows = {row["id"]: row for row in job_manager.get_jobs(10)}
    assert rows[first]["status"] == "running"
    assert rows[second]["status"] == "queued"
    assert "В очереди" in rows[second]["step_text"]

    job_manager._update_job(first, status="done", finished_at="t", step_text="Завершено")
    job_manager._pump_queue(str(episode.resolve()))
    rows = {row["id"]: row for row in job_manager.get_jobs(10)}
    assert rows[second]["status"] == "running"


def test_stop_removes_queued_job(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(job_manager, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(job_manager, "HISTORY_PATH", tmp_path / "jobs_history.json")
    monkeypatch.setattr(job_manager, "_tail_log_loop", lambda *args, **kwargs: None)
    monkeypatch.setattr(job_manager.subprocess, "Popen", _Alive)
    episode = tmp_path / "episode"
    job_manager.start_job("generation", episode, ["python", "-c", "a"])
    queued = job_manager.start_job("generation", episode, ["python", "-c", "b"])
    assert job_manager.stop_job(queued) is True
    row = next(item for item in job_manager.get_jobs(10) if item["id"] == queued)
    assert row["status"] == "stopped"
