from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from linguadub.domain.job import Job, JobStatus
from linguadub.domain.segment import Segment
from linguadub.files import write_jsonl
from linguadub.repository import JobRepository

FIELDS = ("id", "start_ms", "end_ms", "speaker", "source_text", "zh_text")
SPEAKER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _validated_speaker(value: str | None, segment_id: str) -> str:
    speaker = (value or "").strip()
    if not SPEAKER_PATTERN.fullmatch(speaker):
        raise RuntimeError(
            f"invalid speaker for {segment_id}; use 1-64 letters, numbers, dots, "
            "underscores, or hyphens"
        )
    return speaker


def load_segments(path: Path) -> list[Segment]:
    segments: list[Segment] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                segments.append(Segment.model_validate(json.loads(line)))
    return segments


def export_review(job: Job, _repository: JobRepository, stage: str, output: Path) -> Path:
    if stage not in {"transcript", "translation"}:
        raise ValueError("stage must be transcript or translation")
    source_key = (
        "translation_draft"
        if stage == "translation" and job.artifacts.get("translation_draft")
        else "transcript_approved" if stage == "translation" else "transcript_segments"
    )
    source = Path(job.artifacts.get(source_key, ""))
    if not source.is_file():
        if stage == "translation":
            raise RuntimeError("approve transcript before exporting translation review")
        raise RuntimeError("transcript segments missing")
    segments = load_segments(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, delimiter="\t")
        writer.writeheader()
        for segment in segments:
            writer.writerow(
                {
                    "id": segment.id,
                    "start_ms": segment.start_ms,
                    "end_ms": segment.end_ms,
                    "speaker": segment.speaker,
                    "source_text": segment.source_text_approved or segment.source_text_raw,
                    "zh_text": segment.zh_text_approved or segment.zh_text_draft or "",
                }
            )
    return output


def import_review(job: Job, repository: JobRepository, stage: str, review_file: Path) -> Path:
    if stage not in {"transcript", "translation"}:
        raise ValueError("stage must be transcript or translation")
    source_key = "transcript_approved" if stage == "translation" else "transcript_segments"
    source = Path(job.artifacts.get(source_key, ""))
    if not source.is_file():
        raise RuntimeError("transcript segments missing")
    segments = load_segments(source)
    by_id = {segment.id: segment for segment in segments}
    with review_file.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fieldnames = set(reader.fieldnames or ())
        rows = list(reader)
    row_ids = [row.get("id") for row in rows]
    if len(row_ids) != len(set(row_ids)):
        raise RuntimeError("review IDs must be unique")
    if set(row_ids) != set(by_id):
        raise RuntimeError("review IDs must exactly match transcript segment IDs")
    for row in rows:
        segment = by_id[row["id"]]
        if int(row["start_ms"]) != segment.start_ms or int(row["end_ms"]) != segment.end_ms:
            raise RuntimeError(f"review timestamps changed for {segment.id}")
        if "speaker" in fieldnames:
            reviewed_speaker = _validated_speaker(row.get("speaker"), segment.id)
            if stage == "translation" and reviewed_speaker != segment.speaker:
                raise RuntimeError(
                    f"speaker changed during translation review for {segment.id}"
                )
            segment.speaker = reviewed_speaker
        if stage == "transcript":
            approved = (row.get("source_text") or "").strip()
            if not approved:
                raise RuntimeError(f"approved transcript is empty for {segment.id}")
            segment.source_text_approved = approved
            segment.status = "transcript_approved"
        else:
            if not segment.source_text_approved:
                raise RuntimeError("approve transcript before importing translation")
            approved = (row.get("zh_text") or "").strip()
            if not approved:
                raise RuntimeError(f"approved translation is empty for {segment.id}")
            segment.zh_text_approved = approved
            segment.status = "translation_approved"

    relative = (
        "transcript/transcript.approved.jsonl"
        if stage == "transcript"
        else "translation/translation.approved.jsonl"
    )
    output = repository.job_dir(job.id) / relative
    write_jsonl(output, list(by_id.values()))
    artifact_key = "transcript_approved" if stage == "transcript" else "translation_approved"
    job.artifacts[artifact_key] = str(output)
    if stage == "translation":
        job.status = JobStatus.TRANSLATION_REVIEW
    repository.save(job)
    return output

