import csv
from pathlib import Path

from linguadub.domain.job import Job, SourceFile
from linguadub.domain.segment import Segment
from linguadub.files import write_jsonl
from linguadub.repository import JobRepository
from linguadub.review import export_review, import_review, load_segments
from linguadub.settings import Settings


def test_transcript_and_translation_review_round_trip(tmp_path: Path) -> None:
    settings = Settings(project_root=tmp_path, jobs_root=tmp_path / "jobs", database_path=tmp_path / "db")
    repository = JobRepository(settings)
    repository.create_layout("job-1")
    job = Job(
        id="job-1",
        title="Review",
        source_language="en",
        source=SourceFile(path="/tmp/input.mp4", sha256="a" * 64, size_bytes=1),
    )
    raw = repository.job_dir(job.id) / "transcript/segments.jsonl"
    write_jsonl(raw, [Segment(id="seg-0001", start_ms=0, end_ms=1000, source_lang="en", source_text_raw="Helo")])
    job.artifacts["transcript_segments"] = str(raw)
    repository.save(job)

    transcript_tsv = export_review(job, repository, "transcript", tmp_path / "transcript.tsv")
    rows = list(csv.DictReader(transcript_tsv.open(encoding="utf-8-sig"), delimiter="\t"))
    rows[0]["source_text"] = "Hello"
    with transcript_tsv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    approved_path = import_review(job, repository, "transcript", transcript_tsv)
    assert load_segments(approved_path)[0].source_text_approved == "Hello"

    job = repository.load(job.id)
    translation_tsv = export_review(job, repository, "translation", tmp_path / "translation.tsv")
    rows = list(csv.DictReader(translation_tsv.open(encoding="utf-8-sig"), delimiter="\t"))
    rows[0]["zh_text"] = "你好"
    with translation_tsv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    translated_path = import_review(job, repository, "translation", translation_tsv)
    assert load_segments(translated_path)[0].zh_text_approved == "你好"

