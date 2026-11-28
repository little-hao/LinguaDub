from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from linguadub.domain.job import Job
from linguadub.files import atomic_write_json
from linguadub.settings import Settings

JOB_DIRS = (
    "source",
    "audio",
    "transcript",
    "translation",
    "voice",
    "aligned",
    "render",
    "qc",
    "logs",
)


class JobRepository:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.jobs_root.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.settings.database_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _init_db(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    job_path TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def job_dir(self, job_id: str) -> Path:
        return self.settings.jobs_root / job_id

    def create_layout(self, job_id: str) -> Path:
        root = self.job_dir(job_id)
        root.mkdir(parents=True, exist_ok=False)
        for directory in JOB_DIRS:
            (root / directory).mkdir()
        return root

    def save(self, job: Job) -> None:
        job.updated_at = datetime.now(UTC)
        job_path = self.job_dir(job.id) / "job.json"
        atomic_write_json(job_path, job)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO jobs (id, title, status, source_path, job_path, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    status=excluded.status,
                    source_path=excluded.source_path,
                    job_path=excluded.job_path,
                    updated_at=excluded.updated_at
                """,
                (
                    job.id,
                    job.title,
                    job.status.value,
                    job.source.path,
                    str(job_path),
                    job.updated_at.isoformat(),
                ),
            )

    def load(self, job_id: str) -> Job:
        path = self.job_dir(job_id) / "job.json"
        if not path.exists():
            raise FileNotFoundError(f"job not found: {job_id}")
        return Job.model_validate(json.loads(path.read_text(encoding="utf-8")))

    def list(self) -> list[dict[str, str]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, title, status, source_path, updated_at FROM jobs ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

