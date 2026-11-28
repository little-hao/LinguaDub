from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from linguadub.domain.job import Job
from linguadub.repository import JobRepository
from linguadub.resources import directory_size, resource_snapshot


def build_job_status(job: Job, repository: JobRepository) -> dict[str, Any]:
    running = next(
        (record for record in reversed(tuple(job.stages.values())) if record.status == "running"),
        None,
    )
    active_stage = running.name if running else None
    elapsed_seconds = None
    if running:
        elapsed_seconds = max(0.0, (datetime.now(UTC) - running.started_at).total_seconds())

    checkpoint_path = repository.job_dir(job.id) / "transcript" / "chunks" / "checkpoint.json"
    completed_chunks = 0
    total_chunks = 0
    if checkpoint_path.is_file():
        try:
            checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            checkpoint = {}
        completed_chunks = len(set(checkpoint.get("completed_chunks", [])))
        total_chunks = len(checkpoint.get("signature", {}).get("core_ranges_ms", []))

    progress_percent = (
        round(completed_chunks / total_chunks * 100, 1) if total_chunks else None
    )
    display_status = (
        "cancelling" if running and job.status.value == "cancelled" else "running" if running else job.status.value
    )
    return {
        "job_id": job.id,
        "title": job.title,
        "status": display_status,
        "persisted_status": job.status.value,
        "active_stage": active_stage,
        "stage_elapsed_seconds": round(elapsed_seconds, 1)
        if elapsed_seconds is not None
        else None,
        "completed_chunks": completed_chunks,
        "total_chunks": total_chunks,
        "progress_percent": progress_percent,
        "job_size_bytes": directory_size(repository.job_dir(job.id)),
        "resources": resource_snapshot(repository.settings.project_root),
    }


def format_job_status(status: dict[str, Any]) -> str:
    lines = [
        f"任务：{status['job_id']} ({status['title']})",
        f"状态：{status['status']}",
    ]
    if status["active_stage"]:
        lines.append(
            f"当前阶段：{status['active_stage']} "
            f"({status['stage_elapsed_seconds']:.1f}s)"
        )
    if status["total_chunks"]:
        lines.append(
            f"分块进度：{status['completed_chunks']}/{status['total_chunks']} "
            f"({status['progress_percent']:.1f}%)"
        )
    lines.append(f"任务目录：{status['job_size_bytes'] / 1024**2:.1f} MiB")
    resources = status["resources"]
    if resources.get("memory_free_percent") is not None:
        lines.append(f"内存空闲：{resources['memory_free_percent']}%")
    if resources.get("swap_used_bytes") is not None:
        lines.append(f"swap：{resources['swap_used_bytes'] / 1024**3:.2f} GiB")
    lines.append(f"磁盘可用：{resources['disk_free_bytes'] / 1024**3:.2f} GiB")
    return "\n".join(lines)
