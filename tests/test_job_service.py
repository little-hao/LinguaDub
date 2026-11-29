import hashlib
from pathlib import Path

import pytest

from linguadub.job_service import initialize_job
from linguadub.repository import JobRepository
from linguadub.settings import Settings


def _context(tmp_path: Path):
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "jobs.sqlite3",
        minimum_free_bytes=1,
    )
    return settings, JobRepository(settings)


def test_initialize_job_records_source_without_copying(tmp_path: Path) -> None:
    settings, repository = _context(tmp_path)
    video = tmp_path / "日本語 sample.mp4"
    video.write_bytes(b"synthetic-video")

    job = initialize_job(video, "ja", "测试任务", repository, settings)

    assert job.source_language == "ja"
    assert job.title == "测试任务"
    assert job.source.path == str(video.resolve())
    assert job.source.sha256 == hashlib.sha256(b"synthetic-video").hexdigest()
    assert job.source.size_bytes == len(b"synthetic-video")
    assert repository.load(job.id).id == job.id
    assert not any((repository.job_dir(job.id) / "source").iterdir())


def test_initialize_job_validates_language_and_source(tmp_path: Path) -> None:
    settings, repository = _context(tmp_path)
    video = tmp_path / "input.mp4"
    video.write_bytes(b"video")

    with pytest.raises(ValueError, match="language"):
        initialize_job(video, "fr", None, repository, settings)
    with pytest.raises(FileNotFoundError, match="not found"):
        initialize_job(tmp_path / "missing.mp4", "en", None, repository, settings)
