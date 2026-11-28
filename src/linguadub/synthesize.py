from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from linguadub.cer import backtranscribe_chinese, character_error_rate
from linguadub.domain.job import Job, JobStatus
from linguadub.domain.segment import Segment
from linguadub.domain.voice import VoiceReference
from linguadub.files import atomic_write_json, write_jsonl
from linguadub.orchestrator import Orchestrator
from linguadub.process import ProcessCancelled, run_process
from linguadub.repository import JobRepository
from linguadub.resources import ensure_memory_headroom
from linguadub.review import load_segments
from linguadub.settings import Settings

CONSERVATIVE_GENERATION = {
    "temperature": 0.5,
    "top_p": 0.8,
    "top_k": 20,
}


def _qwen_generation_options(source_language: str, attempt: int) -> dict[str, float | int]:
    """按实测策略选择采样参数，日语首轮保留模型默认值。"""
    if source_language.lower() == "en" or (
        source_language.lower() == "ja" and attempt >= 2
    ):
        return dict(CONSERVATIVE_GENERATION)
    return {}


def _load_voice(path: Path) -> VoiceReference:
    return VoiceReference.model_validate(json.loads(path.read_text(encoding="utf-8")))


def _system_tts(
    segment: Segment,
    output: Path,
    settings: Settings,
    log_path: Path,
    voice: str,
    rate: int,
    cancel_path: Path | None = None,
) -> None:
    say = shutil.which("say")
    if not say:
        raise RuntimeError("macOS say command not found")
    aiff = output.with_suffix(".aiff")
    say_result = run_process(
        [say, "-v", voice, "-r", str(rate), "-o", str(aiff), segment.zh_text_approved or ""],
        log_path=log_path.with_suffix(".say.log"),
        cancel_path=cancel_path,
    )
    if not settings.ffmpeg:
        raise RuntimeError("ffmpeg not found")
    run_process(
        [settings.ffmpeg, "-y", "-i", str(aiff), "-ar", "24000", "-ac", "1", str(output)],
        log_path=log_path,
        cancel_path=cancel_path,
    )
    aiff.unlink(missing_ok=True)
    segment.tts_backend = f"macos_say:{voice}:{rate}wpm"
    segment.tts_attempt = 1
    if say_result.returncode != 0:
        raise RuntimeError("system TTS failed")


def _qwen_batch_tts(
    segments: list[Segment],
    output_dir: Path,
    settings: Settings,
    log_path: Path,
    reference: VoiceReference,
    attempt: int,
    cancel_path: Path | None = None,
    clone_mode: str = "icl",
    generation: dict[str, float | int] | None = None,
) -> tuple[dict[str, Path], int | None]:
    if not settings.mlx_python:
        raise RuntimeError("MLX Python not found; set LINGUADUB_MLX_PYTHON")
    if not 1 <= len(segments) <= 3:
        raise ValueError("Qwen batch must contain one to three segments")
    worker = Path(__file__).with_name("qwen_batch_worker.py")
    request_path = output_dir / f"batch_attempt{attempt}_{segments[0].id}.json"
    request = {
        "model": settings.qwen_model,
        "language": "chinese",
        "clone_mode": clone_mode,
        "seed": _batch_seed(segments, attempt),
        "generation": generation or {},
        "items": [
            {
                "id": segment.id,
                "text": segment.zh_text_approved or "",
                "ref_audio": reference.audio_path,
                "ref_text": reference.ref_text,
                "output_dir": str(output_dir),
                "prefix": f"{segment.id}_attempt{attempt}",
            }
            for segment in segments
        ],
    }
    atomic_write_json(request_path, request)
    command = [
        settings.mlx_python,
        str(worker),
        "--request",
        str(request_path),
    ]
    result = run_process(command, log_path=log_path, cancel_path=cancel_path)
    response = None
    for line in reversed(result.stdout.splitlines()):
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "outputs" in candidate:
            response = candidate
            break
    if response is None:
        raise RuntimeError("Qwen batch worker returned no output manifest")
    outputs = {segment_id: Path(path) for segment_id, path in response["outputs"].items()}
    if set(outputs) != {segment.id for segment in segments}:
        raise RuntimeError("Qwen batch output IDs do not match request")
    for segment in segments:
        segment.tts_backend = "qwen3_base_8bit"
        segment.tts_attempt = attempt
        segment.tts_qwen_attempts = attempt
    return outputs, response.get("mlx_peak_memory_bytes")


def _batch_seed(segments: list[Segment], attempt: int) -> int:
    material = f"{attempt}:" + ":".join(segment.id for segment in segments)
    return int.from_bytes(hashlib.sha256(material.encode()).digest()[:4], "big")


def _chunks(segments: list[Segment], size: int = 3) -> list[list[Segment]]:
    return [segments[index : index + size] for index in range(0, len(segments), size)]


def _speaker_batches(
    segments: list[Segment], speaker_override: str | None = None
) -> list[tuple[str, list[Segment]]]:
    """按说话人保留首次出现顺序分组，再分成最多三句的短批次。"""
    groups: dict[str, list[Segment]] = {}
    for segment in segments:
        routed_speaker = speaker_override or segment.speaker
        groups.setdefault(routed_speaker, []).append(segment)
    return [
        (routed_speaker, batch)
        for routed_speaker, speaker_segments in groups.items()
        for batch in _chunks(speaker_segments)
    ]


def _quality_gate(
    segment: Segment,
    audio: Path,
    repository: JobRepository,
    job: Job,
    settings: Settings,
    attempt: int,
    cancel_path: Path | None = None,
) -> float:
    qc_dir = repository.job_dir(job.id) / "voice" / "backtranscription"
    qc_dir.mkdir(parents=True, exist_ok=True)
    prefix = qc_dir / f"{segment.id}_attempt{attempt}"
    hypothesis, _ = backtranscribe_chinese(
        audio,
        prefix,
        settings,
        repository.job_dir(job.id) / "logs" / f"tts_qc_{segment.id}_attempt{attempt}.log",
        cancel_path=cancel_path,
    )
    return character_error_rate(segment.zh_text_approved or "", hypothesis)


def synthesize(
    job: Job,
    repository: JobRepository,
    orchestrator: Orchestrator,
    settings: Settings,
    *,
    backend: str = "system",
    voice: str = "Tingting",
    rate: int = 160,
    speaker: str | None = None,
) -> Job:
    approved = Path(job.artifacts.get("translation_approved", ""))
    if not approved.is_file():
        raise RuntimeError("approved translation missing")
    segments = load_segments(approved)
    output_dir = repository.job_dir(job.id) / "voice" / "segments"
    output_dir.mkdir(parents=True, exist_ok=True)
    if backend not in {"system", "qwen"}:
        raise ValueError("backend must be system or qwen")

    with orchestrator.stage(job, "synthesize", JobStatus.VOICED) as record:
        cancel_path = orchestrator.cancel_path(job)
        outputs: list[str] = []
        mlx_peaks: list[int] = []
        if backend == "system":
            for segment in segments:
                output = output_dir / f"{segment.id}.wav"
                log = repository.job_dir(job.id) / "logs" / f"tts_{segment.id}.log"
                _system_tts(segment, output, settings, log, voice, rate, cancel_path)
                segment.status = "voiced"
                outputs.append(str(output))
        else:
            clone_mode = "speaker_embedding" if job.source_language == "ja" else "icl"
            for batch_index, (routed_speaker, batch) in enumerate(
                _speaker_batches(segments, speaker), start=1
            ):
                manifest = Path(
                    job.artifacts.get(f"voice_reference_{routed_speaker}", "")
                )
                if not manifest.is_file():
                    for segment in batch:
                        output = output_dir / f"{segment.id}.wav"
                        log = repository.job_dir(job.id) / "logs" / f"tts_{segment.id}.log"
                        _system_tts(
                            segment, output, settings, log, voice, rate, cancel_path
                        )
                        segment.tts_fallback_reason = (
                            f"missing_voice_reference:{routed_speaker}"
                        )
                        segment.status = "fallback_system_missing_voice_reference"
                        outputs.append(str(output))
                    continue
                reference = _load_voice(manifest)
                if reference.speaker != routed_speaker:
                    raise RuntimeError(
                        f"voice reference speaker mismatch: expected {routed_speaker}, "
                        f"got {reference.speaker}"
                    )
                best: dict[str, tuple[float, Path, int]] = {}
                accepted: dict[str, Path] = {}
                failures: dict[str, Exception] = {}
                try:
                    ensure_memory_headroom()
                    generated, peak = _qwen_batch_tts(
                        batch,
                        output_dir,
                        settings,
                        repository.job_dir(job.id)
                        / "logs"
                        / f"tts_batch_{batch_index}_attempt1.log",
                        reference,
                        1,
                        cancel_path,
                        clone_mode,
                        _qwen_generation_options(job.source_language, 1),
                    )
                    if peak is not None:
                        mlx_peaks.append(peak)
                    retry: list[Segment] = []
                    for segment in batch:
                        audio = generated[segment.id]
                        cer = _quality_gate(
                            segment, audio, repository, job, settings, 1, cancel_path
                        )
                        best[segment.id] = (cer, audio, 1)
                        if cer <= 0.15:
                            accepted[segment.id] = audio
                        elif cer <= 0.30:
                            retry.append(segment)
                    if retry:
                        ensure_memory_headroom()
                        retried, peak = _qwen_batch_tts(
                            retry,
                            output_dir,
                            settings,
                            repository.job_dir(job.id)
                            / "logs"
                            / f"tts_batch_{batch_index}_attempt2.log",
                            reference,
                            2,
                            cancel_path,
                            clone_mode,
                            _qwen_generation_options(job.source_language, 2),
                        )
                        if peak is not None:
                            mlx_peaks.append(peak)
                        for segment in retry:
                            audio = retried[segment.id]
                            cer = _quality_gate(
                                segment, audio, repository, job, settings, 2, cancel_path
                            )
                            if cer < best[segment.id][0]:
                                best[segment.id] = (cer, audio, 2)
                            if best[segment.id][0] <= 0.30:
                                accepted[segment.id] = best[segment.id][1]
                except ProcessCancelled:
                    raise
                except (OSError, RuntimeError, ValueError) as exc:
                    for segment in batch:
                        failures[segment.id] = exc

                for segment in batch:
                    output = output_dir / f"{segment.id}.wav"
                    log = repository.job_dir(job.id) / "logs" / f"tts_{segment.id}.log"
                    if segment.id in accepted:
                        selected_cer, selected_audio, selected_attempt = best[segment.id]
                        if selected_audio != output:
                            selected_audio.replace(output)
                        segment.cer = selected_cer
                        segment.tts_attempt = selected_attempt
                        segment.status = "voiced_qwen_qc_passed"
                    else:
                        qwen_attempts = segment.tts_attempt
                        _system_tts(
                            segment, output, settings, log, voice, rate, cancel_path
                        )
                        segment.tts_attempt = qwen_attempts + 1
                        if segment.id in best:
                            segment.cer = best[segment.id][0]
                        failure = failures.get(segment.id)
                        segment.tts_fallback_reason = (
                            f"qwen_error:{failure}"
                            if failure
                            else f"qwen_cer:{segment.cer:.4f}"
                        )
                        segment.status = (
                            "fallback_system_after_error" if failure else "fallback_system"
                        )
                    outputs.append(str(output))
        manifest = repository.job_dir(job.id) / "voice" / "voiced_segments.jsonl"
        write_jsonl(manifest, segments)
        job.artifacts["voiced_segments"] = str(manifest)
        record.outputs = [*outputs, str(manifest)]
        record.exit_code = 0
        if mlx_peaks:
            record.metrics["mlx_peak_memory_bytes"] = max(mlx_peaks)
        if backend == "qwen":
            record.metrics["qwen_generation_policy"] = (
                "english_conservative_all_attempts"
                if job.source_language == "en"
                else "japanese_default_then_conservative_retry"
                if job.source_language == "ja"
                else "model_default"
            )
    return job

