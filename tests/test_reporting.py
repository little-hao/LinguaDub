from pathlib import Path

from linguadub.domain.job import Job, SourceFile
from linguadub.domain.segment import Segment
from linguadub.files import write_jsonl
from linguadub.reporting import build_report
from linguadub.repository import JobRepository
from linguadub.settings import Settings


def test_build_report_without_optional_artifacts(tmp_path: Path) -> None:
    settings = Settings(project_root=tmp_path, jobs_root=tmp_path / "jobs", database_path=tmp_path / "db")
    repository = JobRepository(settings)
    repository.create_layout("job-1")
    job = Job(
        id="job-1",
        title="Report",
        source_language="ja",
        source=SourceFile(path="/tmp/input.mp4", sha256="b" * 64, size_bytes=10),
    )
    repository.save(job)
    report = build_report(job, repository)
    assert report["status"] == "created"
    assert report["segments"]["count"] == 0


def test_build_report_counts_raw_transcript_segments(tmp_path: Path) -> None:
    settings = Settings(project_root=tmp_path, jobs_root=tmp_path / "jobs", database_path=tmp_path / "db")
    repository = JobRepository(settings)
    repository.create_layout("job-2")
    transcript = repository.job_dir("job-2") / "transcript" / "segments.jsonl"
    write_jsonl(
        transcript,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=1000,
                source_lang="en",
                source_text_raw="hello",
            )
        ],
    )
    job = Job(
        id="job-2",
        title="Transcript report",
        source_language="en",
        source=SourceFile(path="/tmp/input.mp4", sha256="c" * 64, size_bytes=10),
        artifacts={"transcript_segments": str(transcript)},
    )
    repository.save(job)
    assert build_report(job, repository)["segments"]["count"] == 1

