from __future__ import annotations

from linguadub.domain.job import Job
from linguadub.orchestrator import Orchestrator
from linguadub.process import run_process
from linguadub.settings import Settings


def extract(job: Job, orchestrator: Orchestrator, settings: Settings) -> Job:
    if not settings.ffmpeg:
        raise RuntimeError("ffmpeg not found; set LINGUADUB_FFMPEG")
    if job.status.value == "created":
        raise RuntimeError("run probe before extract")
    source_48k = orchestrator.artifact(job, "audio/source_48k.wav")
    asr_16k = orchestrator.artifact(job, "audio/asr_16k_mono.wav")
    command_48k = [
        settings.ffmpeg,
        "-y",
        "-i",
        str(job.source_path),
        "-vn",
        "-ar",
        "48000",
        "-c:a",
        "pcm_s16le",
        str(source_48k),
    ]
    command_16k = [
        settings.ffmpeg,
        "-y",
        "-i",
        str(source_48k),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(asr_16k),
    ]
    with orchestrator.stage(job, "extract", job.status) as record:
        first = run_process(
            command_48k,
            log_path=orchestrator.artifact(job, "logs/extract_48k.log"),
            cancel_path=orchestrator.cancel_path(job),
        )
        second = run_process(
            command_16k,
            log_path=orchestrator.artifact(job, "logs/extract_16k.log"),
            cancel_path=orchestrator.cancel_path(job),
        )
        job.artifacts["audio_source_48k"] = str(source_48k)
        job.artifacts["audio_asr_16k"] = str(asr_16k)
        record.command = command_48k + ["&&"] + command_16k
        record.exit_code = second.returncode
        record.metrics["peak_rss_bytes"] = max(first.peak_rss_bytes, second.peak_rss_bytes)
        record.elapsed_seconds = first.elapsed_seconds + second.elapsed_seconds
        record.outputs = [str(source_48k), str(asr_16k)]
    return job

