import csv
from pathlib import Path

import pytest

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
    assert list(rows[0]) == ["id", "start_ms", "end_ms", "speaker", "source_text", "zh_text"]
    rows[0]["speaker"] = "spk-host"
    rows[0]["source_text"] = "Hello"
    with transcript_tsv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    approved_path = import_review(job, repository, "transcript", transcript_tsv)
    assert load_segments(approved_path)[0].source_text_approved == "Hello"
    assert load_segments(approved_path)[0].speaker == "spk-host"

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
    assert load_segments(translated_path)[0].speaker == "spk-host"


def _raw_review_job(tmp_path: Path, job_id: str = "job-review"):
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "db",
    )
    repository = JobRepository(settings)
    repository.create_layout(job_id)
    job = Job(
        id=job_id,
        title="Review validation",
        source_language="ja",
        source=SourceFile(path="/tmp/input.mp4", sha256="b" * 64, size_bytes=1),
    )
    raw = repository.job_dir(job.id) / "transcript/segments.jsonl"
    write_jsonl(
        raw,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=1000,
                source_lang="ja",
                source_text_raw="テスト",
            )
        ],
    )
    job.artifacts["transcript_segments"] = str(raw)
    repository.save(job)
    return job, repository


@pytest.mark.parametrize("speaker", ["", "../spk", "spk name", "=cmd", "a" * 65])
def test_transcript_review_rejects_invalid_speaker(tmp_path: Path, speaker: str) -> None:
    job, repository = _raw_review_job(tmp_path)
    review = export_review(job, repository, "transcript", tmp_path / "review.tsv")
    rows = list(csv.DictReader(review.open(encoding="utf-8-sig"), delimiter="\t"))
    rows[0]["speaker"] = speaker
    with review.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(RuntimeError, match="invalid speaker"):
        import_review(job, repository, "transcript", review)


def test_review_without_speaker_column_preserves_existing_value(tmp_path: Path) -> None:
    job, repository = _raw_review_job(tmp_path)
    review = tmp_path / "legacy.tsv"
    with review.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("id", "start_ms", "end_ms", "source_text", "zh_text"),
            delimiter="\t",
        )
        writer.writeheader()
        writer.writerow(
            {
                "id": "seg-0001",
                "start_ms": 0,
                "end_ms": 1000,
                "source_text": "テストです",
                "zh_text": "",
            }
        )

    approved = import_review(job, repository, "transcript", review)

    segment = load_segments(approved)[0]
    assert segment.speaker == "spk-01"
    assert segment.source_text_approved == "テストです"


def test_translation_review_cannot_change_approved_speaker(tmp_path: Path) -> None:
    job, repository = _raw_review_job(tmp_path)
    transcript = export_review(job, repository, "transcript", tmp_path / "transcript.tsv")
    rows = list(csv.DictReader(transcript.open(encoding="utf-8-sig"), delimiter="\t"))
    rows[0]["speaker"] = "spk-a"
    with transcript.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    import_review(job, repository, "transcript", transcript)

    job = repository.load(job.id)
    translation = export_review(job, repository, "translation", tmp_path / "translation.tsv")
    rows = list(csv.DictReader(translation.open(encoding="utf-8-sig"), delimiter="\t"))
    rows[0]["speaker"] = "spk-b"
    rows[0]["zh_text"] = "测试"
    with translation.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(RuntimeError, match="speaker changed during translation"):
        import_review(job, repository, "translation", translation)


def test_review_rejects_duplicate_ids(tmp_path: Path) -> None:
    job, repository = _raw_review_job(tmp_path)
    review = export_review(job, repository, "transcript", tmp_path / "review.tsv")
    rows = list(csv.DictReader(review.open(encoding="utf-8-sig"), delimiter="\t"))
    with review.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows([rows[0], rows[0]])

    with pytest.raises(RuntimeError, match="review IDs must be unique"):
        import_review(job, repository, "transcript", review)


def test_translation_export_prefers_generated_draft(tmp_path: Path) -> None:
    job, repository = _raw_review_job(tmp_path)
    transcript = export_review(job, repository, "transcript", tmp_path / "transcript.tsv")
    import_review(job, repository, "transcript", transcript)
    job = repository.load(job.id)
    segment = load_segments(Path(job.artifacts["transcript_approved"]))[0]
    segment.zh_text_draft = "自动翻译草稿"
    draft = repository.job_dir(job.id) / "translation/translation.draft.jsonl"
    write_jsonl(draft, [segment])
    job.artifacts["translation_draft"] = str(draft)
    repository.save(job)

    review = export_review(job, repository, "translation", tmp_path / "translation.tsv")

    assert "自动翻译草稿" in review.read_text(encoding="utf-8-sig")

