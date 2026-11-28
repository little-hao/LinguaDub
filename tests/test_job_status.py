import json
from pathlib import Path

from linguadub.domain.job import Job, SourceFile
from linguadub.files import atomic_write_json
from linguadub.job_status import build_job_status, format_job_status
from linguadub.repository import JobRepository
from linguadub.settings import Settings


def test_status_reports_checkpoint_progress(tmp_path: Path) -> None:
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
        title="Progress",
        source_language="ja",
        source=SourceFile(path="/tmp/a.mp4", sha256="a" * 64, size_bytes=1),
    )
    repository.save(job)
    checkpoint = repository.job_dir(job.id) / "transcript" / "chunks" / "checkpoint.json"
    atomic_write_json(
        checkpoint,
        {
            "signature": {"core_ranges_ms": [[0, 1000], [1000, 2000], [2000, 3000]]},
            "completed_chunks": [0, 1],
        },
    )
    status = build_job_status(job, repository)
    assert status["completed_chunks"] == 2
    assert status["total_chunks"] == 3
    assert status["progress_percent"] == 66.7
    assert "2/3" in format_job_status(status)
    json.dumps(status)
