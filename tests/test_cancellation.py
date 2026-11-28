import sys
import threading
import time
from pathlib import Path

import pytest

from linguadub.domain.job import Job, JobStatus, SourceFile
from linguadub.orchestrator import Orchestrator
from linguadub.process import ProcessCancelled, run_process
from linguadub.repository import JobRepository
from linguadub.settings import Settings


def test_process_does_not_start_when_cancel_was_requested(tmp_path: Path) -> None:
    marker = tmp_path / "CANCEL_REQUESTED"
    marker.touch()
    with pytest.raises(ProcessCancelled):
        run_process([sys.executable, "-c", "raise SystemExit(99)"], cancel_path=marker)


def test_running_process_is_terminated_after_cancel(tmp_path: Path) -> None:
    marker = tmp_path / "CANCEL_REQUESTED"
    timer = threading.Timer(0.2, marker.touch)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(ProcessCancelled):
            run_process(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                cancel_path=marker,
            )
    finally:
        timer.cancel()
    assert time.monotonic() - started < 3


def test_large_process_output_does_not_block() -> None:
    result = run_process([sys.executable, "-c", "print('x' * 200000)"])
    assert len(result.stdout.strip()) == 200000


def test_cancel_and_clear_restore_previous_status(tmp_path: Path) -> None:
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "jobs.sqlite3",
        minimum_free_bytes=1,
    )
    repository = JobRepository(settings)
    repository.create_layout("job-1")
    job = Job(
        id="job-1",
        title="Cancel",
        source_language="en",
        source=SourceFile(path="/tmp/a.mp4", sha256="a" * 64, size_bytes=1),
        status=JobStatus.PROBED,
    )
    repository.save(job)
    orchestrator = Orchestrator(repository)
    orchestrator.request_cancel(job)
    assert repository.load(job.id).status == JobStatus.CANCELLED
    orchestrator.clear_cancel(repository.load(job.id))
    assert repository.load(job.id).status == JobStatus.PROBED
    assert not orchestrator.cancel_path(job).exists()
    orchestrator.clear_cancel(repository.load(job.id))
    assert repository.load(job.id).status == JobStatus.PROBED


def test_repeated_stage_preserves_previous_attempt(tmp_path: Path) -> None:
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "jobs.sqlite3",
        minimum_free_bytes=1,
    )
    repository = JobRepository(settings)
    repository.create_layout("job-history")
    job = Job(
        id="job-history",
        title="History",
        source_language="en",
        source=SourceFile(path="/tmp/a.mp4", sha256="b" * 64, size_bytes=1),
    )
    repository.save(job)
    orchestrator = Orchestrator(repository)
    with orchestrator.stage(job, "probe", JobStatus.PROBED):
        pass
    with orchestrator.stage(job, "probe", JobStatus.PROBED):
        pass
    saved = repository.load(job.id)
    assert len(saved.stage_history) == 1
    assert saved.stage_history[0].name == "probe"
    assert saved.stage_history[0].status == "completed"
