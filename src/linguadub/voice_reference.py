from __future__ import annotations

from linguadub.domain.job import Job
from linguadub.domain.voice import VoiceReference
from linguadub.files import atomic_write_json
from linguadub.orchestrator import Orchestrator
from linguadub.process import run_process
from linguadub.repository import JobRepository
from linguadub.review import SPEAKER_PATTERN
from linguadub.settings import Settings


def select_voice_reference(
    job: Job,
    repository: JobRepository,
    orchestrator: Orchestrator,
    settings: Settings,
    *,
    speaker: str,
    start_ms: int,
    end_ms: int,
    ref_text: str,
    authorization: str,
) -> VoiceReference:
    if not settings.ffmpeg:
        raise RuntimeError("ffmpeg not found")
    if not SPEAKER_PATTERN.fullmatch(speaker):
        raise ValueError(
            "speaker must contain 1-64 letters, numbers, dots, underscores, or hyphens"
        )
    source_audio = job.artifacts.get("audio_source_48k")
    if not source_audio:
        raise RuntimeError("source audio missing; run extract first")
    output = repository.job_dir(job.id) / "voice" / f"{speaker}.wav"
    duration_ms = end_ms - start_ms
    reference = VoiceReference(
        speaker=speaker,
        audio_path=str(output),
        ref_text=ref_text,
        source_start_ms=start_ms,
        source_end_ms=end_ms,
        authorization=authorization,
    )
    command = [
        settings.ffmpeg,
        "-y",
        "-ss",
        f"{start_ms / 1000:.3f}",
        "-i",
        source_audio,
        "-t",
        f"{duration_ms / 1000:.3f}",
        "-ar",
        "24000",
        "-ac",
        "1",
        str(output),
    ]
    run_process(
        command,
        log_path=repository.job_dir(job.id) / "logs" / f"voice_{speaker}.log",
        cancel_path=orchestrator.cancel_path(job),
    )
    manifest = repository.job_dir(job.id) / "voice" / f"{speaker}.json"
    atomic_write_json(manifest, reference)
    job.artifacts[f"voice_reference_{speaker}"] = str(manifest)
    job.artifacts[f"voice_reference_audio_{speaker}"] = str(output)
    repository.save(job)
    return reference

