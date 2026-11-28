from __future__ import annotations

import re
from pathlib import Path

from linguadub.domain.job import Job, JobStatus
from linguadub.domain.qc import QCReport
from linguadub.files import atomic_write_json
from linguadub.media import duration_seconds
from linguadub.orchestrator import Orchestrator
from linguadub.process import run_process
from linguadub.repository import JobRepository
from linguadub.settings import Settings


def quality_control(
    job: Job, repository: JobRepository, orchestrator: Orchestrator, settings: Settings
) -> QCReport:
    if not settings.ffmpeg or not settings.ffprobe:
        raise RuntimeError("ffmpeg and ffprobe are required")
    video = Path(job.artifacts.get("render_hardsub", ""))
    if not video.is_file():
        raise RuntimeError("rendered hardsub video missing")
    source_duration = float(job.media.get("format", {}).get("duration", 0))
    cancel_path = orchestrator.cancel_path(job)
    output_duration = duration_seconds(settings.ffprobe, video, cancel_path=cancel_path)
    delta_ms = round(abs(output_duration - source_duration) * 1000)
    report = QCReport(duration_delta_ms=delta_ms)
    if delta_ms > 50:
        report.failures.append(f"duration delta {delta_ms}ms exceeds 50ms")

    loudness = run_process(
        [settings.ffmpeg, "-i", str(video), "-af", "ebur128=peak=true", "-f", "null", "-"],
        log_path=repository.job_dir(job.id) / "logs" / "qc_loudness.log",
        cancel_path=cancel_path,
    )
    integrated = re.findall(r"I:\s*(-?[0-9.]+) LUFS", loudness.stderr)
    peaks = re.findall(r"Peak:\s*(-?[0-9.]+) dBFS", loudness.stderr)
    if integrated:
        report.integrated_lufs = float(integrated[-1])
    if peaks:
        report.true_peak_dbfs = float(peaks[-1])
    if report.integrated_lufs is None or not -17 <= report.integrated_lufs <= -15:
        report.failures.append("integrated loudness is outside -16±1 LUFS")
    if report.true_peak_dbfs is None or report.true_peak_dbfs > -1.0:
        report.failures.append("true peak exceeds -1.0 dBFS")

    qc_dir = repository.job_dir(job.id) / "qc"
    for percent in (5, 25, 50, 75, 95):
        timestamp = output_duration * percent / 100
        frame = qc_dir / f"frame_{percent:02d}.png"
        run_process(
            [
                settings.ffmpeg,
                "-y",
                "-ss",
                f"{timestamp:.3f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                str(frame),
            ],
            log_path=repository.job_dir(job.id) / "logs" / f"qc_frame_{percent:02d}.log",
            cancel_path=cancel_path,
        )
        report.subtitle_frames.append(str(frame))
    report.passed = not report.failures
    report_path = qc_dir / "report.json"
    target_status = JobStatus.QC_PASSED if report.passed else JobStatus.QC_FAILED
    with orchestrator.stage(job, "qc", target_status) as record:
        atomic_write_json(report_path, report)
        job.artifacts["qc_report"] = str(report_path)
        record.exit_code = 0
        record.outputs = [str(report_path), *report.subtitle_frames]
    return report

