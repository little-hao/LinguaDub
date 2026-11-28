from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(UTC)


class JobStatus(StrEnum):
    CREATED = "created"
    PROBED = "probed"
    TRANSCRIBED = "transcribed"
    TRANSCRIPT_REVIEW = "transcript_review"
    TRANSLATED = "translated"
    TRANSLATION_REVIEW = "translation_review"
    VOICED = "voiced"
    ALIGNED = "aligned"
    RENDERED = "rendered"
    QC_PASSED = "qc_passed"
    QC_FAILED = "qc_failed"
    CANCELLED = "cancelled"


class StageRecord(BaseModel):
    name: str
    status: str
    started_at: datetime
    completed_at: datetime | None = None
    elapsed_seconds: float | None = None
    command: list[str] = Field(default_factory=list)
    exit_code: int | None = None
    outputs: list[str] = Field(default_factory=list)
    error: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)


class SourceFile(BaseModel):
    path: str
    sha256: str
    size_bytes: int


class Job(BaseModel):
    schema_version: int = 1
    id: str
    title: str
    source_language: str
    target_language: str = "zh"
    status: JobStatus = JobStatus.CREATED
    source: SourceFile
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    stages: dict[str, StageRecord] = Field(default_factory=dict)
    media: dict[str, Any] = Field(default_factory=dict)
    artifacts: dict[str, str] = Field(default_factory=dict)
    stage_history: list[StageRecord] = Field(default_factory=list)

    @property
    def source_path(self) -> Path:
        return Path(self.source.path)

