from pathlib import Path

from linguadub.domain.job import Job, JobStatus, SourceFile
from linguadub.repository import JobRepository
from linguadub.settings import Settings
from linguadub.workflow import invalidate_from


def test_invalidate_synthesize_clears_downstream_only(tmp_path: Path) -> None:
    settings = Settings(project_root=tmp_path, jobs_root=tmp_path / "jobs", database_path=tmp_path / "db")
    repository = JobRepository(settings)
    repository.create_layout("job-1")
    job = Job(
        id="job-1",
        title="Invalidate",
        source_language="en",
        source=SourceFile(path="/tmp/a.mp4", sha256="a" * 64, size_bytes=1),
        status=JobStatus.QC_PASSED,
        artifacts={
            "translation_approved": "/tmp/translation.jsonl",
            "voiced_segments": "/tmp/voice.jsonl",
            "aligned_audio": "/tmp/aligned.wav",
            "render_hardsub": "/tmp/output.mp4",
            "qc_report": "/tmp/qc.json",
        },
    )
    repository.save(job)
    invalidate_from(job, repository, "synthesize")
    assert job.status == JobStatus.TRANSLATION_REVIEW
    assert "translation_approved" in job.artifacts
    assert "voiced_segments" not in job.artifacts
    assert "aligned_audio" not in job.artifacts
    assert "render_hardsub" not in job.artifacts

