from pathlib import Path

from linguadub.domain.job import Job, JobStatus, SourceFile
from linguadub.repository import JobRepository
from linguadub.settings import Settings


def test_repository_round_trip(tmp_path: Path) -> None:
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "jobs.sqlite3",
    )
    repository = JobRepository(settings)
    repository.create_layout("job-1")
    job = Job(
        id="job-1",
        title="Test",
        source_language="en",
        source=SourceFile(path="/tmp/video.mp4", sha256="a" * 64, size_bytes=123),
    )
    repository.save(job)
    loaded = repository.load("job-1")
    assert loaded.id == job.id
    assert loaded.status is JobStatus.CREATED
    assert repository.list()[0]["title"] == "Test"

