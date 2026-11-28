from __future__ import annotations

import json

from linguadub.domain.job import Job, JobStatus
from linguadub.files import atomic_write_json
from linguadub.orchestrator import Orchestrator
from linguadub.process import run_process
from linguadub.settings import Settings


def probe(job: Job, orchestrator: Orchestrator, settings: Settings) -> Job:
    if not settings.ffprobe:
        raise RuntimeError("ffprobe not found; set LINGUADUB_FFPROBE")
    output = orchestrator.artifact(job, "source/probe.json")
    command = [
        settings.ffprobe,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(job.source_path),
    ]
    with orchestrator.stage(job, "probe", JobStatus.PROBED) as record:
        result = run_process(
            command,
            log_path=orchestrator.artifact(job, "logs/probe.log"),
            cancel_path=orchestrator.cancel_path(job),
        )
        media = json.loads(result.stdout)
        atomic_write_json(output, media)
        job.media = media
        job.artifacts["probe"] = str(output)
        record.command = command
        record.exit_code = result.returncode
        record.metrics["peak_rss_bytes"] = result.peak_rss_bytes
        record.outputs = [str(output)]
    return job

