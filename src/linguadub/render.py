from __future__ import annotations

from pathlib import Path

from linguadub.domain.job import Job, JobStatus
from linguadub.files import atomic_write_json
from linguadub.media import srt_timestamp
from linguadub.orchestrator import Orchestrator
from linguadub.process import run_process
from linguadub.repository import JobRepository
from linguadub.review import load_segments
from linguadub.settings import Settings
from linguadub.subtitle_detection import detect_existing_subtitles


def wrap_subtitle(text: str, max_chars: int = 24) -> str:
    compact = text.strip()
    if len(compact) <= max_chars:
        return compact
    target = len(compact) // 2
    punctuation = "，。！？；：、,.!?;:"
    candidates = [index + 1 for index, char in enumerate(compact) if char in punctuation]
    split = min(candidates, key=lambda index: abs(index - target)) if candidates else target
    if split < max_chars // 2 or len(compact) - split < max_chars // 2:
        split = target
    return f"{compact[:split]}\n{compact[split:]}"


def _write_srt(path: Path, segments_path: Path) -> None:
    segments = load_segments(segments_path)
    blocks: list[str] = []
    for index, segment in enumerate(segments, start=1):
        text = wrap_subtitle(segment.zh_text_approved or "")
        blocks.append(
            f"{index}\n{srt_timestamp(segment.start_ms)} --> {srt_timestamp(segment.end_ms)}\n{text}\n"
        )
    path.write_text("\n".join(blocks), encoding="utf-8")


def render(
    job: Job, repository: JobRepository, orchestrator: Orchestrator, settings: Settings
) -> Job:
    if not settings.ffmpeg:
        raise RuntimeError("ffmpeg is required")
    audio = Path(job.artifacts.get("aligned_audio", ""))
    translation = Path(job.artifacts.get("translation_approved", ""))
    if not audio.is_file() or not translation.is_file():
        raise RuntimeError("aligned audio and approved translation are required")
    output_dir = repository.job_dir(job.id) / "render"
    srt = output_dir / "zh.srt"
    clean = output_dir / "dubbed_soft_sub.mp4"
    burned = output_dir / "dubbed_hardsub.mp4"
    _write_srt(srt, translation)
    if not settings.ffprobe:
        raise RuntimeError("ffprobe is required")
    detection = detect_existing_subtitles(
        settings.ffmpeg, settings.ffprobe, job.source_path, job.media
    )
    detection_path = output_dir / "source_subtitle_detection.json"
    atomic_write_json(detection_path, detection)
    margin_v = detection["recommended_margin_v"]
    style = (
        "FontName=PingFang SC,FontSize=18,PrimaryColour=&H00FFFFFF,"
        "OutlineColour=&H80000000,BorderStyle=1,Outline=1,Shadow=0,Alignment=2,"
        f"MarginV={margin_v}"
    )
    with orchestrator.stage(job, "render", JobStatus.RENDERED) as record:
        cancel_path = orchestrator.cancel_path(job)
        clean_command = [
            settings.ffmpeg,
            "-y",
            "-i",
            str(job.source_path),
            "-i",
            str(audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            str(clean),
        ]
        run_process(
            clean_command,
            log_path=repository.job_dir(job.id) / "logs" / "render_clean.log",
            cancel_path=cancel_path,
        )
        subtitle_filter = f"subtitles={srt}:force_style='{style}'"
        burned_command = [
            settings.ffmpeg,
            "-y",
            "-i",
            str(job.source_path),
            "-i",
            str(audio),
            "-vf",
            subtitle_filter,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            str(burned),
        ]
        result = run_process(
            burned_command,
            log_path=repository.job_dir(job.id) / "logs" / "render_hardsub.log",
            cancel_path=cancel_path,
        )
        job.artifacts.update(
            {
                "subtitle_srt": str(srt),
                "subtitle_detection": str(detection_path),
                "render_soft": str(clean),
                "render_hardsub": str(burned),
            }
        )
        record.command = burned_command
        record.exit_code = result.returncode
        record.outputs = [str(srt), str(detection_path), str(clean), str(burned)]
    return job

