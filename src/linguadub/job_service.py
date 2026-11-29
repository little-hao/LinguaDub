from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from linguadub.domain.job import Job, SourceFile
from linguadub.files import sha256_file
from linguadub.repository import JobRepository
from linguadub.resources import ensure_disk_headroom
from linguadub.settings import Settings


def _slug(text: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._").lower()
    return value[:32] or "video"


def initialize_job(
    video: Path,
    language: str,
    title: str | None,
    repository: JobRepository,
    settings: Settings,
) -> Job:
    if language not in {"en", "ja"}:
        raise ValueError("language must be 'en' or 'ja'")
    source = video.expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"video file not found: {source}")
    clean_title = title.strip() if title else source.stem
    if not clean_title or len(clean_title) > 200:
        raise ValueError("title must contain 1-200 characters")
    ensure_disk_headroom(
        settings.project_root,
        minimum_free_bytes=settings.minimum_free_bytes,
        estimated_write_bytes=source.stat().st_size * 4,
    )
    digest = sha256_file(source)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    job_id = f"{stamp}-{_slug(source.stem)}-{digest[:8]}"
    repository.create_layout(job_id)
    job = Job(
        id=job_id,
        title=clean_title,
        source_language=language,
        source=SourceFile(
            path=str(source),
            sha256=digest,
            size_bytes=source.stat().st_size,
        ),
    )
    repository.save(job)
    return job
