from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from linguadub.domain.job import Job, JobStatus
from linguadub.domain.segment import Segment
from linguadub.files import atomic_write_json, write_jsonl
from linguadub.media import duration_seconds, srt_timestamp
from linguadub.orchestrator import Orchestrator
from linguadub.process import ProcessResult, run_process
from linguadub.settings import Settings


def _segments_from_whisper(
    path: Path,
    language: str,
    *,
    offset_ms: int = 0,
    starting_index: int = 1,
    require_segments: bool = True,
) -> list[Segment]:
    data = json.loads(path.read_text(encoding="utf-8"))
    segments: list[Segment] = []
    for index, item in enumerate(data.get("transcription", []), start=starting_index):
        offsets = item["offsets"]
        segments.append(
            Segment(
                id=f"seg-{index:04d}",
                start_ms=offset_ms + int(offsets["from"]),
                end_ms=offset_ms + int(offsets["to"]),
                source_lang=language,
                source_text_raw=item.get("text", "").strip(),
            )
        )
    if not segments and require_segments:
        raise RuntimeError("whisper returned no transcription segments")
    return segments


def _chunk_ranges(duration_ms: int, maximum_ms: int) -> list[tuple[int, int]]:
    if duration_ms <= 0 or maximum_ms <= 0:
        raise ValueError("duration and maximum chunk length must be positive")
    return [
        (start, min(start + maximum_ms, duration_ms))
        for start in range(0, duration_ms, maximum_ms)
    ]


def _silence_midpoints(output: str) -> list[int]:
    starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9.]+)", output)]
    ends = [float(value) for value in re.findall(r"silence_end:\s*([0-9.]+)", output)]
    return [round((start + end) * 500) for start, end in zip(starts, ends, strict=False)]


def _silence_aligned_ranges(
    duration_ms: int,
    maximum_ms: int,
    silence_points_ms: list[int],
    *,
    search_window_ms: int = 15_000,
) -> list[tuple[int, int]]:
    if duration_ms <= 0 or maximum_ms <= 0:
        raise ValueError("duration and maximum chunk length must be positive")
    ranges: list[tuple[int, int]] = []
    start = 0
    minimum_chunk_ms = max(1000, maximum_ms // 4)
    while duration_ms - start > maximum_ms + search_window_ms:
        target = start + maximum_ms
        candidates = [
            point
            for point in silence_points_ms
            if start + minimum_chunk_ms <= point < duration_ms
            and abs(point - target) <= search_window_ms
        ]
        boundary = min(candidates, key=lambda point: abs(point - target)) if candidates else target
        ranges.append((start, boundary))
        start = boundary
    ranges.append((start, duration_ms))
    return ranges


def _whisper_command(
    settings: Settings, model: Path, audio: Path, language: str, prefix: Path
) -> list[str]:
    assert settings.whisper is not None
    return [
        settings.whisper,
        "-m",
        str(model),
        "-f",
        str(audio),
        "-l",
        language,
        "-oj",
        "-osrt",
        "-of",
        str(prefix),
        "-t",
        "4",
    ]


def _write_source_srt(path: Path, segments: list[Segment]) -> None:
    blocks = [
        f"{index}\n{srt_timestamp(segment.start_ms)} --> "
        f"{srt_timestamp(segment.end_ms)}\n{segment.source_text_raw}\n"
        for index, segment in enumerate(segments, start=1)
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")


def _global_whisper_items(
    path: Path, offset_ms: int, *, core_start_ms: int, core_end_ms: int
) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    output: list[dict[str, Any]] = []
    for item in data.get("transcription", []):
        global_start = offset_ms + int(item["offsets"]["from"])
        if not core_start_ms <= global_start < core_end_ms:
            continue
        copied = dict(item)
        copied["offsets"] = {
            "from": global_start,
            "to": offset_ms + int(item["offsets"]["to"]),
        }
        output.append(copied)
    return output


def _normalized_with_positions(text: str) -> tuple[str, list[int]]:
    normalized: list[str] = []
    positions: list[int] = []
    digit_equivalents = str.maketrans("0123456789０１２３４５６７８９", "零一二三四五六七八九零一二三四五六七八九")
    for position, character in enumerate(text):
        if not character.isalnum():
            continue
        for folded in character.translate(digit_equivalents).casefold():
            normalized.append(folded)
            positions.append(position)
    return "".join(normalized), positions


def _deduplicate_segment_overlaps(segments: list[Segment]) -> list[Segment]:
    merged: list[Segment] = []
    for segment in segments:
        if not merged:
            merged.append(segment)
            continue
        previous = merged[-1]
        if segment.start_ms < previous.end_ms:
            previous_text, _ = _normalized_with_positions(previous.source_text_raw)
            current_text, current_positions = _normalized_with_positions(segment.source_text_raw)
            maximum = min(len(previous_text), len(current_text))
            overlap = next(
                (
                    length
                    for length in range(maximum, 3, -1)
                    if previous_text.endswith(current_text[:length])
                ),
                0,
            )
            if overlap:
                cut = current_positions[overlap - 1] + 1
                remainder = segment.source_text_raw[cut:].lstrip(" ,.;:!?\uff0c\u3002\uff01\uff1f\u3001")
                if not remainder:
                    continue
                segment.source_text_raw = remainder
                segment.start_ms = previous.end_ms
            else:
                previous.end_ms = max(previous.start_ms + 1, segment.start_ms)
        merged.append(segment)
    for index, segment in enumerate(merged, start=1):
        segment.id = f"seg-{index:04d}"
    return merged


def _checkpoint_signature(
    audio: Path,
    model: Path,
    *,
    language: str,
    duration_ms: int,
    maximum_chunk_ms: int,
    overlap_ms: int,
    ranges: list[tuple[int, int]],
) -> dict[str, Any]:
    audio_stat = audio.stat()
    model_stat = model.stat()
    return {
        "schema_version": 1,
        "audio_path": str(audio.resolve()),
        "audio_size_bytes": audio_stat.st_size,
        "audio_mtime_ns": audio_stat.st_mtime_ns,
        "model_path": str(model.resolve()),
        "model_size_bytes": model_stat.st_size,
        "language": language,
        "duration_ms": duration_ms,
        "maximum_chunk_ms": maximum_chunk_ms,
        "overlap_ms": overlap_ms,
        "core_ranges_ms": [list(item) for item in ranges],
    }


def _load_completed_chunks(
    path: Path, signature: dict[str, Any], *, enabled: bool
) -> set[int]:
    if not enabled or not path.is_file():
        return set()
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()
    if checkpoint.get("signature") != signature:
        return set()
    return {int(index) for index in checkpoint.get("completed_chunks", [])}


def transcribe(job: Job, orchestrator: Orchestrator, settings: Settings) -> Job:
    if job.source_language not in {"en", "ja"}:
        raise RuntimeError("v0.1 transcribe supports explicit language 'en' or 'ja'")
    if not settings.whisper:
        raise RuntimeError("whisper-cli not found; set LINGUADUB_WHISPER")
    if not settings.whisper_model:
        raise RuntimeError("Whisper model not configured; set LINGUADUB_WHISPER_MODEL")
    if not settings.ffprobe:
        raise RuntimeError("ffprobe not found; set LINGUADUB_FFPROBE")
    model = Path(settings.whisper_model).expanduser().resolve()
    if not model.exists():
        raise RuntimeError(f"Whisper model not found: {model}")
    audio = Path(job.artifacts.get("audio_asr_16k", ""))
    if not audio.is_file():
        raise RuntimeError("ASR audio missing; run extract before transcribe")

    prefix = orchestrator.artifact(job, "transcript/whisper")
    raw_json = prefix.with_suffix(".json")
    raw_srt = prefix.with_suffix(".srt")
    segments_path = orchestrator.artifact(job, "transcript/segments.jsonl")
    manifest_path = orchestrator.artifact(job, "transcript/chunks/manifest.json")
    checkpoint_path = orchestrator.artifact(job, "transcript/chunks/checkpoint.json")
    cancel_path = orchestrator.cancel_path(job)
    duration_ms = math.ceil(
        duration_seconds(settings.ffprobe, audio, cancel_path=cancel_path) * 1000
    )
    maximum_chunk_ms = settings.asr_chunk_seconds * 1000
    ranges = _chunk_ranges(duration_ms, maximum_chunk_ms)
    overlap_ms = settings.asr_chunk_overlap_seconds * 1000
    silence_points: list[int] = []
    silence_result: ProcessResult | None = None
    if len(ranges) > 1:
        if not settings.ffmpeg:
            raise RuntimeError("ffmpeg is required for chunked transcription")
        silence_result = run_process(
            [
                settings.ffmpeg,
                "-hide_banner",
                "-i",
                str(audio),
                "-af",
                "silencedetect=noise=-35dB:d=0.45",
                "-f",
                "null",
                "-",
            ],
            log_path=orchestrator.artifact(job, "logs/transcribe_silence_detection.log"),
            cancel_path=cancel_path,
        )
        silence_points = _silence_midpoints(silence_result.stderr)
        ranges = _silence_aligned_ranges(duration_ms, maximum_chunk_ms, silence_points)
    previous_record = job.stages.get("transcribe")
    resume_chunks = bool(
        previous_record and previous_record.status in {"cancelled", "failed"}
    )
    signature = _checkpoint_signature(
        audio,
        model,
        language=job.source_language,
        duration_ms=duration_ms,
        maximum_chunk_ms=settings.asr_chunk_seconds * 1000,
        overlap_ms=overlap_ms,
        ranges=ranges,
    )
    completed_chunks = _load_completed_chunks(
        checkpoint_path, signature, enabled=resume_chunks
    )

    with orchestrator.stage(job, "transcribe", JobStatus.TRANSCRIPT_REVIEW) as record:
        commands: list[list[str]] = []
        results: list[ProcessResult] = [silence_result] if silence_result else []
        all_segments: list[Segment] = []
        all_items: list[dict[str, Any]] = []

        if len(ranges) == 1:
            command = _whisper_command(settings, model, audio, job.source_language, prefix)
            result = run_process(
                command,
                log_path=orchestrator.artifact(job, "logs/transcribe.log"),
                cancel_path=cancel_path,
            )
            commands.append(command)
            results.append(result)
            all_segments = _segments_from_whisper(raw_json, job.source_language)
        else:
            assert settings.ffmpeg is not None
            chunks_dir = manifest_path.parent
            chunks_dir.mkdir(parents=True, exist_ok=True)
            manifest_chunks: list[dict[str, int]] = []
            reused_chunks = 0
            atomic_write_json(
                checkpoint_path,
                {
                    "signature": signature,
                    "completed_chunks": sorted(completed_chunks),
                },
            )
            for chunk_index, (start_ms, end_ms) in enumerate(ranges):
                orchestrator.check_cancelled(job)
                analysis_start_ms = max(0, start_ms - overlap_ms)
                analysis_end_ms = min(duration_ms, end_ms + overlap_ms)
                chunk_audio = chunks_dir / f"chunk_{chunk_index:04d}.wav"
                chunk_prefix = chunks_dir / f"chunk_{chunk_index:04d}"
                extract_command = [
                    settings.ffmpeg,
                    "-y",
                    "-ss",
                    f"{analysis_start_ms / 1000:.3f}",
                    "-t",
                    f"{(analysis_end_ms - analysis_start_ms) / 1000:.3f}",
                    "-i",
                    str(audio),
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    str(chunk_audio),
                ]
                command = _whisper_command(
                    settings, model, chunk_audio, job.source_language, chunk_prefix
                )
                chunk_json = chunk_prefix.with_suffix(".json")
                can_reuse = chunk_index in completed_chunks and chunk_json.is_file()
                if can_reuse:
                    reused_chunks += 1
                else:
                    try:
                        extracted = run_process(
                            extract_command,
                            log_path=orchestrator.artifact(
                                job, f"logs/transcribe_chunk_{chunk_index:04d}_extract.log"
                            ),
                            cancel_path=cancel_path,
                        )
                        result = run_process(
                            command,
                            log_path=orchestrator.artifact(
                                job, f"logs/transcribe_chunk_{chunk_index:04d}.log"
                            ),
                            cancel_path=cancel_path,
                        )
                        results.extend([extracted, result])
                    finally:
                        chunk_audio.unlink(missing_ok=True)
                chunk_segments = _segments_from_whisper(
                    chunk_json,
                    job.source_language,
                    offset_ms=analysis_start_ms,
                    starting_index=len(all_segments) + 1,
                    require_segments=False,
                )
                owned_segments = [
                    segment
                    for segment in chunk_segments
                    if start_ms <= segment.start_ms < end_ms
                ]
                for index, segment in enumerate(owned_segments, start=len(all_segments) + 1):
                    segment.id = f"seg-{index:04d}"
                all_segments.extend(owned_segments)
                all_items.extend(
                    _global_whisper_items(
                        chunk_json,
                        analysis_start_ms,
                        core_start_ms=start_ms,
                        core_end_ms=end_ms,
                    )
                )
                commands.extend([extract_command, command])
                manifest_chunks.append(
                    {
                        "index": chunk_index,
                        "core_start_ms": start_ms,
                        "core_end_ms": end_ms,
                        "analysis_start_ms": analysis_start_ms,
                        "analysis_end_ms": analysis_end_ms,
                    }
                )
                if not can_reuse:
                    completed_chunks.add(chunk_index)
                    atomic_write_json(
                        checkpoint_path,
                        {
                            "signature": signature,
                            "completed_chunks": sorted(completed_chunks),
                        },
                    )

            if not all_segments:
                raise RuntimeError("whisper returned no transcription segments")

            all_segments = _deduplicate_segment_overlaps(all_segments)
            all_items = [
                {
                    "offsets": {"from": segment.start_ms, "to": segment.end_ms},
                    "text": segment.source_text_raw,
                }
                for segment in all_segments
            ]
            atomic_write_json(
                raw_json,
                {"language": job.source_language, "transcription": all_items},
            )
            _write_source_srt(raw_srt, all_segments)
            atomic_write_json(
                manifest_path,
                {
                    "duration_ms": duration_ms,
                    "maximum_chunk_ms": settings.asr_chunk_seconds * 1000,
                    "overlap_ms": overlap_ms,
                    "boundary_strategy": "silence_aligned",
                    "silence_points_ms": silence_points,
                    "chunks": manifest_chunks,
                    "commands": commands,
                    "reused_chunk_count": reused_chunks,
                },
            )

        write_jsonl(segments_path, all_segments)
        job.artifacts.update(
            {
                "transcript_json": str(raw_json),
                "transcript_srt": str(raw_srt),
                "transcript_segments": str(segments_path),
            }
        )
        if len(ranges) > 1:
            job.artifacts["transcript_chunk_manifest"] = str(manifest_path)
        record.command = commands[0]
        record.exit_code = results[-1].returncode if results else 0
        record.metrics.update(
            {
                "audio_duration_ms": duration_ms,
                "chunk_count": len(ranges),
                "chunk_maximum_ms": settings.asr_chunk_seconds * 1000,
                "chunk_overlap_ms": overlap_ms,
                "silence_point_count": len(silence_points),
                "reused_chunk_count": reused_chunks if len(ranges) > 1 else 0,
                "peak_rss_bytes": max(
                    (result.peak_rss_bytes for result in results), default=0
                ),
                "process_elapsed_seconds": sum(result.elapsed_seconds for result in results),
            }
        )
        record.outputs = [str(raw_json), str(raw_srt), str(segments_path)]
        if len(ranges) > 1:
            record.outputs.append(str(manifest_path))
    return job
