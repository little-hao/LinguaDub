from __future__ import annotations

import shutil

from linguadub.align import align
from linguadub.domain.job import Job, JobStatus
from linguadub.orchestrator import Orchestrator
from linguadub.quality_control import quality_control
from linguadub.render import render
from linguadub.repository import JobRepository
from linguadub.settings import Settings
from linguadub.stages.extract import extract
from linguadub.stages.probe import probe
from linguadub.stages.transcribe import transcribe
from linguadub.synthesize import synthesize
from linguadub.translation import translate

REVIEW_STATES = {JobStatus.TRANSCRIPT_REVIEW, JobStatus.TRANSLATION_REVIEW}

STAGE_ORDER = ("probe", "extract", "transcribe", "translate", "synthesize", "align", "render", "qc")
ARTIFACT_STAGE = {
    "probe": "probe",
    "audio_source_48k": "extract",
    "audio_asr_16k": "extract",
    "transcript_json": "transcribe",
    "transcript_srt": "transcribe",
    "transcript_segments": "transcribe",
    "transcript_chunk_manifest": "transcribe",
    "transcript_approved": "transcribe",
    "translation_draft": "translate",
    "translation_initial": "translate",
    "translation_approved": "translate",
    "voiced_segments": "synthesize",
    "aligned_audio": "align",
    "aligned_segments": "align",
    "subtitle_srt": "render",
    "subtitle_detection": "render",
    "render_soft": "render",
    "render_hardsub": "render",
    "qc_report": "qc",
}


def invalidate_from(job: Job, repository: JobRepository, stage: str) -> None:
    start = STAGE_ORDER.index(stage)
    invalid = set(STAGE_ORDER[start:])
    for key, owner in tuple(ARTIFACT_STAGE.items()):
        if owner in invalid:
            job.artifacts.pop(key, None)
    for name in invalid:
        previous = job.stages.pop(name, None)
        if previous is not None:
            job.stage_history.append(previous.model_copy(deep=True))
    if stage in {"probe", "extract", "transcribe"}:
        job.status = JobStatus.CREATED if stage == "probe" else JobStatus.PROBED
    elif stage == "translate":
        job.status = JobStatus.TRANSCRIPT_REVIEW
    elif stage == "synthesize":
        job.status = JobStatus.TRANSLATION_REVIEW
    elif stage == "align":
        job.status = JobStatus.VOICED
    elif stage == "render":
        job.status = JobStatus.ALIGNED
    else:
        job.status = JobStatus.RENDERED
    repository.save(job)


def resume(
    job: Job,
    repository: JobRepository,
    orchestrator: Orchestrator,
    settings: Settings,
    *,
    backend: str = "system",
    translation_backend: str = "manual",
    voice: str = "Tingting",
    rate: int = 160,
    until: JobStatus | None = None,
) -> Job:
    while True:
        if job.status == JobStatus.CANCELLED:
            raise RuntimeError(
                f"job {job.id} is cancelled; use 'linguadub resume {job.id} --clear-cancel'"
            )
        if until is not None and job.status == until:
            return job
        if job.status == JobStatus.CREATED:
            job = probe(job, orchestrator, settings)
            continue
        if "audio_asr_16k" not in job.artifacts:
            job = extract(job, orchestrator, settings)
            continue
        if "transcript_segments" not in job.artifacts:
            job = transcribe(job, orchestrator, settings)
            continue
        if "transcript_approved" not in job.artifacts:
            return job
        if "translation_draft" not in job.artifacts:
            job = translate(
                job,
                repository,
                orchestrator,
                settings,
                backend=translation_backend,
            )
            continue
        if "translation_approved" not in job.artifacts:
            return job
        if "voiced_segments" not in job.artifacts or job.status == JobStatus.TRANSLATION_REVIEW:
            job = synthesize(
                job,
                repository,
                orchestrator,
                settings,
                backend=backend,
                voice=voice,
                rate=rate,
            )
            continue
        if "aligned_audio" not in job.artifacts:
            job = align(job, repository, orchestrator, settings)
            continue
        if "render_hardsub" not in job.artifacts:
            job = render(job, repository, orchestrator, settings)
            continue
        if "qc_report" not in job.artifacts:
            quality_control(job, repository, orchestrator, settings)
            job = repository.load(job.id)
            continue
        return job


def clean_generated(job: Job, repository: JobRepository) -> None:
    root = repository.job_dir(job.id).resolve()
    for directory in ("voice/segments", "voice/backtranscription", "aligned", "render", "qc"):
        target = (root / directory).resolve()
        if root not in target.parents:
            raise RuntimeError("refusing to clean path outside job directory")
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
    generated_keys = {
        "voiced_segments",
        "aligned_audio",
        "aligned_segments",
        "subtitle_srt",
        "subtitle_detection",
        "render_soft",
        "render_hardsub",
        "qc_report",
    }
    for key in generated_keys:
        job.artifacts.pop(key, None)
    for stage in ("synthesize", "align", "render", "qc"):
        job.stages.pop(stage, None)
    job.status = JobStatus.TRANSLATION_REVIEW
    repository.save(job)


def rerun_stage(
    job: Job,
    stage: str,
    repository: JobRepository,
    orchestrator: Orchestrator,
    settings: Settings,
    *,
    backend: str = "system",
    translation_backend: str = "manual",
    voice: str = "Tingting",
    rate: int = 160,
) -> Job:
    if stage not in STAGE_ORDER:
        raise ValueError(
            "stage must be probe, extract, transcribe, translate, synthesize, align, render, or qc"
        )
    invalidate_from(job, repository, stage)
    actions = {
        "probe": lambda: probe(job, orchestrator, settings),
        "extract": lambda: extract(job, orchestrator, settings),
        "transcribe": lambda: transcribe(job, orchestrator, settings),
        "translate": lambda: translate(
            job, repository, orchestrator, settings, backend=translation_backend
        ),
        "synthesize": lambda: synthesize(
            job, repository, orchestrator, settings, backend=backend, voice=voice, rate=rate
        ),
        "align": lambda: align(job, repository, orchestrator, settings),
        "render": lambda: render(job, repository, orchestrator, settings),
    }
    if stage == "qc":
        quality_control(job, repository, orchestrator, settings)
        return repository.load(job.id)
    return actions[stage]()

