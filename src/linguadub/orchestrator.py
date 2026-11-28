from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from linguadub.domain.job import Job, JobStatus, StageRecord
from linguadub.process import ProcessCancelled
from linguadub.repository import JobRepository
from linguadub.resources import directory_size, ensure_disk_headroom, resource_snapshot


class Orchestrator:
    def __init__(self, repository: JobRepository):
        self.repository = repository

    @contextmanager
    def stage(self, job: Job, name: str, target_status: JobStatus) -> Iterator[StageRecord]:
        self.check_cancelled(job)
        job_root = self.repository.job_dir(job.id)
        current_bytes = directory_size(job_root)
        if current_bytes > self.repository.settings.maximum_job_bytes:
            raise RuntimeError(
                f"job size {current_bytes / 1024**3:.2f} GiB exceeds configured "
                f"limit {self.repository.settings.maximum_job_bytes / 1024**3:.2f} GiB"
            )
        ensure_disk_headroom(
            self.repository.settings.project_root,
            minimum_free_bytes=self.repository.settings.minimum_free_bytes,
        )
        previous_record = job.stages.get(name)
        if previous_record is not None and previous_record.status != "running":
            job.stage_history.append(previous_record.model_copy(deep=True))
        started = datetime.now(UTC)
        record = StageRecord(
            name=name,
            status="running",
            started_at=started,
            metrics={
                "job_size_start_bytes": current_bytes,
                "resource_start": resource_snapshot(self.repository.settings.project_root),
            },
        )
        job.stages[name] = record
        self.repository.save(job)
        try:
            yield record
            final_bytes = directory_size(job_root)
            if final_bytes > self.repository.settings.maximum_job_bytes:
                raise RuntimeError(
                    f"job size {final_bytes / 1024**3:.2f} GiB exceeds configured "
                    f"limit {self.repository.settings.maximum_job_bytes / 1024**3:.2f} GiB"
                )
        except ProcessCancelled as exc:
            completed = datetime.now(UTC)
            record.status = "cancelled"
            record.completed_at = completed
            record.elapsed_seconds = (completed - started).total_seconds()
            record.error = str(exc)
            record.metrics["resource_end"] = resource_snapshot(
                self.repository.settings.project_root
            )
            record.metrics["job_size_end_bytes"] = directory_size(job_root)
            job.status = JobStatus.CANCELLED
            self.repository.save(job)
            raise
        except Exception as exc:
            completed = datetime.now(UTC)
            record.status = "failed"
            record.completed_at = completed
            record.elapsed_seconds = (completed - started).total_seconds()
            record.error = str(exc)
            record.metrics["resource_end"] = resource_snapshot(
                self.repository.settings.project_root
            )
            record.metrics["job_size_end_bytes"] = directory_size(job_root)
            self.repository.save(job)
            raise
        else:
            self.check_cancelled(job)
            completed = datetime.now(UTC)
            record.status = "completed"
            record.completed_at = completed
            record.elapsed_seconds = (completed - started).total_seconds()
            record.metrics["resource_end"] = resource_snapshot(
                self.repository.settings.project_root
            )
            record.metrics["job_size_end_bytes"] = directory_size(job_root)
            job.status = target_status
            self.repository.save(job)

    def artifact(self, job: Job, relative_path: str) -> Path:
        return self.repository.job_dir(job.id) / relative_path

    def cancel_path(self, job: Job) -> Path:
        return self.repository.job_dir(job.id) / "CANCEL_REQUESTED"

    def check_cancelled(self, job: Job) -> None:
        if self.cancel_path(job).exists():
            job.status = JobStatus.CANCELLED
            self.repository.save(job)
            raise ProcessCancelled(f"job {job.id} was cancelled")

    def request_cancel(self, job: Job) -> Path:
        path = self.cancel_path(job)
        if not path.exists():
            path.write_text(job.status.value, encoding="utf-8")
        job.status = JobStatus.CANCELLED
        self.repository.save(job)
        return path

    def clear_cancel(self, job: Job) -> None:
        path = self.cancel_path(job)
        if not path.exists():
            if job.status == JobStatus.CANCELLED:
                raise RuntimeError(f"job {job.id} has no recoverable cancellation marker")
            return
        previous = path.read_text(encoding="utf-8").strip()
        path.unlink(missing_ok=True)
        try:
            job.status = JobStatus(previous)
        except ValueError:
            job.status = JobStatus.CREATED
        self.repository.save(job)

