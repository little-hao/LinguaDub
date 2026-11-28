from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from linguadub.domain.job import Job, JobStatus
from linguadub.files import write_jsonl
from linguadub.media import duration_seconds
from linguadub.orchestrator import Orchestrator
from linguadub.process import run_process
from linguadub.repository import JobRepository
from linguadub.review import load_segments
from linguadub.settings import Settings

MIN_TEMPO = 0.75
MAX_TEMPO = 1.30
MAX_PADDING_SECONDS = 0.75
MAX_PADDING_RATIO = 0.10


@dataclass(frozen=True)
class AlignmentTiming:
    raw_tempo: float
    applied_tempo: float
    padding_seconds: float


def resolve_alignment_timing(generated: float, target: float) -> AlignmentTiming:
    """在安全倍率内对齐；仅允许有限的句末补白。"""
    if generated <= 0 or target <= 0:
        raise ValueError("generated and target durations must be greater than zero")
    raw_tempo = generated / target
    if raw_tempo > MAX_TEMPO:
        raise RuntimeError(
            f"tempo {raw_tempo:.3f} exceeds safe maximum {MAX_TEMPO:.2f}; revise text"
        )
    if raw_tempo >= MIN_TEMPO:
        return AlignmentTiming(raw_tempo, raw_tempo, 0.0)

    padding_seconds = target - generated / MIN_TEMPO
    padding_ratio = padding_seconds / target
    if padding_seconds > MAX_PADDING_SECONDS or padding_ratio > MAX_PADDING_RATIO:
        raise RuntimeError(
            f"tempo {raw_tempo:.3f} requires {padding_seconds:.3f}s padding "
            f"({padding_ratio:.1%}); revise text"
        )
    return AlignmentTiming(raw_tempo, MIN_TEMPO, padding_seconds)


def align(
    job: Job, repository: JobRepository, orchestrator: Orchestrator, settings: Settings
) -> Job:
    if not settings.ffmpeg or not settings.ffprobe:
        raise RuntimeError("ffmpeg and ffprobe are required")
    manifest = Path(job.artifacts.get("voiced_segments", ""))
    if not manifest.is_file():
        raise RuntimeError("voiced segments missing")
    segments = load_segments(manifest)
    aligned_dir = repository.job_dir(job.id) / "aligned" / "segments"
    aligned_dir.mkdir(parents=True, exist_ok=True)
    raw_track = repository.job_dir(job.id) / "aligned" / "dub_raw_48k.wav"
    final_track = repository.job_dir(job.id) / "aligned" / "dub_48k.wav"

    with orchestrator.stage(job, "align", JobStatus.ALIGNED) as record:
        cancel_path = orchestrator.cancel_path(job)
        aligned_files: list[Path] = []
        padding_events: list[dict[str, float | str]] = []
        record.metrics["alignment_padding"] = padding_events
        for segment in segments:
            source = repository.job_dir(job.id) / "voice" / "segments" / f"{segment.id}.wav"
            if not source.exists():
                raise RuntimeError(f"missing TTS audio: {segment.id}")
            generated = duration_seconds(settings.ffprobe, source, cancel_path=cancel_path)
            target = (segment.end_ms - segment.start_ms) / 1000
            try:
                timing = resolve_alignment_timing(generated, target)
            except RuntimeError as exc:
                raise RuntimeError(f"{segment.id} {exc}") from exc
            tempo = timing.applied_tempo
            segment.generated_ms = round(generated * 1000)
            segment.tempo = tempo
            if timing.padding_seconds > 0:
                padding_events.append(
                    {
                        "segment_id": segment.id,
                        "raw_tempo": round(timing.raw_tempo, 6),
                        "applied_tempo": tempo,
                        "padding_seconds": round(timing.padding_seconds, 6),
                    }
                )
            segment.status = (
                "alignment_warning"
                if timing.padding_seconds > 0 or tempo < 0.85 or tempo > 1.18
                else "aligned"
            )
            output = aligned_dir / f"{segment.id}.wav"
            stretched_duration = generated / tempo
            fade_out = max(0.0, stretched_duration - 0.06)
            filter_chain = (
                f"atempo={tempo:.8f},afade=t=in:st=0:d=0.04,"
                f"afade=t=out:st={fade_out:.3f}:d=0.06,apad"
            )
            run_process(
                [
                    settings.ffmpeg,
                    "-y",
                    "-i",
                    str(source),
                    "-af",
                    filter_chain,
                    "-t",
                    f"{target:.3f}",
                    "-ar",
                    "48000",
                    "-ac",
                    "1",
                    str(output),
                ],
                log_path=repository.job_dir(job.id) / "logs" / f"align_{segment.id}.log",
                cancel_path=cancel_path,
            )
            aligned_files.append(output)

        inputs: list[str] = []
        filters: list[str] = []
        mix_labels: list[str] = []
        for index, (segment, audio) in enumerate(zip(segments, aligned_files, strict=True)):
            inputs.extend(["-i", str(audio)])
            label = f"a{index}"
            filters.append(f"[{index}:a]adelay={segment.start_ms}:all=1[{label}]")
            mix_labels.append(f"[{label}]")
        total_duration = float(job.media.get("format", {}).get("duration", 0))
        if total_duration <= 0:
            total_duration = max(segment.end_ms for segment in segments) / 1000
        filters.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:normalize=0,apad[out]"
        )
        mix_command = [
            settings.ffmpeg,
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[out]",
            "-t",
            f"{total_duration:.3f}",
            "-ar",
            "48000",
            "-ac",
            "1",
            str(raw_track),
        ]
        result = run_process(
            mix_command,
            log_path=repository.job_dir(job.id) / "logs" / "align_mix.log",
            cancel_path=cancel_path,
        )
        measure = run_process(
            [
                settings.ffmpeg,
                "-i",
                str(raw_track),
                "-af",
                "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
                "-f",
                "null",
                "-",
            ],
            log_path=repository.job_dir(job.id) / "logs" / "loudnorm_measure.log",
            cancel_path=cancel_path,
        )
        matches = re.findall(r"\{\s*\"input_i\".*?\}", measure.stderr, flags=re.DOTALL)
        if not matches:
            raise RuntimeError("unable to parse loudnorm measurement")
        measured = json.loads(matches[-1])
        loudnorm = (
            "loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:"
            f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
            f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
            f"offset={measured['target_offset']}"
        )
        run_process(
            [
                settings.ffmpeg,
                "-y",
                "-i",
                str(raw_track),
                "-af",
                loudnorm,
                "-ar",
                "48000",
                "-ac",
                "1",
                str(final_track),
            ],
            log_path=repository.job_dir(job.id) / "logs" / "loudnorm_apply.log",
            cancel_path=cancel_path,
        )
        aligned_manifest = repository.job_dir(job.id) / "aligned" / "segments.jsonl"
        write_jsonl(aligned_manifest, segments)
        job.artifacts["aligned_audio"] = str(final_track)
        job.artifacts["aligned_segments"] = str(aligned_manifest)
        record.command = mix_command
        record.exit_code = result.returncode
        record.outputs = [str(final_track), str(aligned_manifest)]
    return job

