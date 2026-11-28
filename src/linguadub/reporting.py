from __future__ import annotations

import json
from pathlib import Path

from linguadub.domain.job import Job
from linguadub.repository import JobRepository
from linguadub.review import load_segments


def build_report(job: Job, repository: JobRepository) -> dict[str, object]:
    stages = {
        name: {
            "status": record.status,
            "elapsed_seconds": record.elapsed_seconds,
            "error": record.error,
            "metrics": record.metrics,
        }
        for name, record in job.stages.items()
    }
    segment_summary: dict[str, object] = {
        "count": 0,
        "fallback_count": 0,
        "retry_count": 0,
        "alignment_warning_count": 0,
        "tempo_min": None,
        "tempo_max": None,
        "speakers": {},
    }
    segment_path = Path()
    for artifact in (
        "aligned_segments",
        "voiced_segments",
        "translation_approved",
        "transcript_approved",
        "transcript_segments",
    ):
        candidate = Path(job.artifacts.get(artifact, ""))
        if candidate.is_file():
            segment_path = candidate
            break
    if segment_path.is_file():
        segments = load_segments(segment_path)
        tempos = [segment.tempo for segment in segments if segment.tempo is not None]
        speakers: dict[str, dict[str, int]] = {}
        for segment in segments:
            summary = speakers.setdefault(
                segment.speaker,
                {
                    "count": 0,
                    "qwen_passed_count": 0,
                    "retry_count": 0,
                    "fallback_count": 0,
                },
            )
            summary["count"] += 1
            if segment.status == "voiced_qwen_qc_passed":
                summary["qwen_passed_count"] += 1
            if segment.tts_qwen_attempts > 1:
                summary["retry_count"] += 1
            if segment.tts_fallback_reason is not None:
                summary["fallback_count"] += 1
        segment_summary = {
            "count": len(segments),
            "fallback_count": sum(segment.tts_fallback_reason is not None for segment in segments),
            "retry_count": sum(segment.tts_qwen_attempts > 1 for segment in segments),
            "alignment_warning_count": sum(segment.status == "alignment_warning" for segment in segments),
            "tempo_min": min(tempos) if tempos else None,
            "tempo_max": max(tempos) if tempos else None,
            "speakers": speakers,
        }
    qc: dict[str, object] | None = None
    qc_path = Path(job.artifacts.get("qc_report", ""))
    if qc_path.is_file():
        qc = json.loads(qc_path.read_text(encoding="utf-8"))
    return {
        "job_id": job.id,
        "title": job.title,
        "status": job.status.value,
        "source_language": job.source_language,
        "target_language": job.target_language,
        "source": job.source.model_dump(mode="json"),
        "stages": stages,
        "stage_history": [record.model_dump(mode="json") for record in job.stage_history],
        "segments": segment_summary,
        "qc": qc,
        "artifacts": job.artifacts,
    }


def write_report(job: Job, repository: JobRepository) -> tuple[Path, Path]:
    report = build_report(job, repository)
    output_dir = repository.job_dir(job.id) / "qc"
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "summary.json"
    markdown_path = output_dir / "summary.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    qc = report.get("qc") or {}
    segments = report["segments"]
    duration_delta = qc.get("duration_delta_ms")
    lines = [
        f"# LinguaDub 任务报告：{job.title}",
        "",
        f"- 任务：`{job.id}`",
        f"- 状态：`{job.status.value}`",
        f"- 源语言：`{job.source_language}`",
        f"- 分段数：{segments.get('count', 0)}",
        f"- 系统音色回退：{segments.get('fallback_count', 0)}",
        f"- Qwen 重试：{segments.get('retry_count', 0)}",
        f"- 对齐警告：{segments.get('alignment_warning_count', 0)}",
        f"- 时长误差：{f'{duration_delta}ms' if duration_delta is not None else '未检查'}",
        f"- 综合响度：{qc.get('integrated_lufs', '未检查')} LUFS",
        f"- 真峰值：{qc.get('true_peak_dbfs', '未检查')} dBFS",
        "",
    ]
    speaker_summaries = segments.get("speakers") or {}
    if speaker_summaries:
        lines.extend(["## 说话人", ""])
        for speaker, summary in speaker_summaries.items():
            lines.append(
                f"- `{speaker}`：{summary['count']} 句，"
                f"Qwen 通过 {summary['qwen_passed_count']}，"
                f"重试 {summary['retry_count']}，"
                f"回退 {summary['fallback_count']}"
            )
        lines.append("")
    lines.extend(["## 阶段", ""])
    for name, stage in report["stages"].items():
        lines.append(
            f"- `{name}`：{stage['status']}，耗时 {stage['elapsed_seconds'] or 0:.3f}s"
        )
        metrics = stage.get("metrics") or {}
        if metrics.get("peak_rss_bytes") is not None:
            lines.append(f"  - 峰值 RSS：{metrics['peak_rss_bytes'] / 1024**2:.1f} MiB")
        if metrics.get("mlx_peak_memory_bytes") is not None:
            lines.append(
                f"  - MLX 峰值：{metrics['mlx_peak_memory_bytes'] / 1024**3:.2f} GiB"
            )
        if metrics.get("audio_duration_ms") is not None:
            lines.append(f"  - 音频时长：{metrics['audio_duration_ms'] / 1000:.3f}s")
        if metrics.get("chunk_count") is not None:
            lines.append(
                f"  - 分块：{metrics['chunk_count']} 块，"
                f"核心区 {metrics['chunk_maximum_ms'] / 1000:.1f}s，"
                f"重叠 {metrics.get('chunk_overlap_ms', 0) / 1000:.3f}s"
            )
        if metrics.get("silence_point_count") is not None:
            lines.append(f"  - 静音候选点：{metrics['silence_point_count']}")
        if metrics.get("reused_chunk_count") is not None:
            lines.append(f"  - 断点复用：{metrics['reused_chunk_count']} 块")
        if metrics.get("job_size_end_bytes") is not None:
            lines.append(f"  - 任务目录：{metrics['job_size_end_bytes'] / 1024**2:.1f} MiB")
        resource_end = metrics.get("resource_end") or {}
        if resource_end.get("memory_free_percent") is not None:
            lines.append(f"  - 结束内存空闲：{resource_end['memory_free_percent']}%")
        if resource_end.get("swap_used_bytes") is not None:
            lines.append(f"  - 结束 swap：{resource_end['swap_used_bytes'] / 1024**3:.2f} GiB")
    if report["stage_history"]:
        lines.extend(["", "## 历史尝试", ""])
        for attempt in report["stage_history"]:
            lines.append(
                f"- `{attempt['name']}`：{attempt['status']}，"
                f"耗时 {attempt.get('elapsed_seconds') or 0:.3f}s"
            )
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path

