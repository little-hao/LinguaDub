from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, TypeVar

import typer

from linguadub.align import align as align_job
from linguadub.doctor import diagnose, format_diagnosis
from linguadub.domain.job import Job, JobStatus, SourceFile
from linguadub.files import sha256_file
from linguadub.job_status import build_job_status, format_job_status
from linguadub.local_ui import serve_ui
from linguadub.orchestrator import Orchestrator
from linguadub.process import ProcessCancelled
from linguadub.quality_control import quality_control
from linguadub.render import render as render_job
from linguadub.reporting import write_report
from linguadub.repository import JobRepository
from linguadub.resources import ensure_disk_headroom
from linguadub.review import export_review as export_review_file
from linguadub.review import import_review as import_review_file
from linguadub.settings import Settings
from linguadub.stages.extract import extract as extract_stage
from linguadub.stages.probe import probe as probe_stage
from linguadub.stages.transcribe import transcribe as transcribe_stage
from linguadub.synthesize import synthesize as synthesize_job
from linguadub.translation import translate as translate_job
from linguadub.translation_evaluation import (
    create_translation_evaluation,
    score_translation_evaluation,
    write_translation_evaluation_report,
)
from linguadub.voice_evaluation import (
    create_voice_evaluation,
    score_voice_evaluation,
    write_voice_evaluation_report,
)
from linguadub.voice_reference import select_voice_reference
from linguadub.workflow import clean_generated, rerun_stage
from linguadub.workflow import resume as resume_job

app = typer.Typer(no_args_is_help=True, help="LinguaDub 本地视频翻译与配音流水线")
T = TypeVar("T")


def _cancellable(action: Callable[[], T]) -> T:
    try:
        return action()
    except ProcessCancelled as exc:
        typer.echo(f"任务已取消：{exc}", err=True)
        raise typer.Exit(130) from exc


def _context() -> tuple[Settings, JobRepository, Orchestrator]:
    settings = Settings.from_env()
    repository = JobRepository(settings)
    return settings, repository, Orchestrator(repository)


def _slug(text: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._").lower()
    return value[:32] or "video"


@app.command()
def doctor() -> None:
    """检查本机、磁盘、媒体工具和 Whisper 配置。"""
    settings = Settings.from_env()
    checks = diagnose(settings)
    typer.echo(format_diagnosis(checks))
    if not checks["ready_for_media"]:
        raise typer.Exit(1)


@app.command("init")
def init_job(
    video: Annotated[
        Path, typer.Argument(exists=True, file_okay=True, dir_okay=False, resolve_path=True)
    ],
    language: Annotated[str, typer.Option("--language", "-l", help="源语言：en 或 ja")],
    title: Annotated[str | None, typer.Option(help="任务标题")] = None,
) -> None:
    """创建任务清单；不复制或上传源视频。"""
    if language not in {"en", "ja"}:
        raise typer.BadParameter("language must be 'en' or 'ja'")
    settings, repository, _ = _context()
    ensure_disk_headroom(
        settings.project_root,
        minimum_free_bytes=settings.minimum_free_bytes,
        estimated_write_bytes=video.stat().st_size * 4,
    )
    digest = sha256_file(video)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    job_id = f"{stamp}-{_slug(video.stem)}-{digest[:8]}"
    repository.create_layout(job_id)
    job = Job(
        id=job_id,
        title=title or video.stem,
        source_language=language,
        source=SourceFile(path=str(video), sha256=digest, size_bytes=video.stat().st_size),
    )
    repository.save(job)
    typer.echo(job_id)
    typer.echo(str(repository.job_dir(job_id)))


@app.command("list")
def list_jobs() -> None:
    """列出本地任务。"""
    _, repository, _ = _context()
    for row in repository.list():
        typer.echo(f"{row['id']}\t{row['status']}\t{row['title']}")


@app.command()
def status(
    job_id: str,
    json_output: Annotated[bool, typer.Option("--json", help="输出 JSON")] = False,
) -> None:
    """查看任务阶段、分块进度和当前资源。"""
    _, repository, _ = _context()
    payload = build_job_status(repository.load(job_id), repository)
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.echo(format_job_status(payload))


@app.command()
def ui(
    host: Annotated[str, typer.Option(help="只允许本机回环地址")] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=0, max=65535)] = 8765,
    no_open: Annotated[bool, typer.Option("--no-open", help="不自动打开浏览器")] = False,
) -> None:
    """启动仅限本机访问的任务看板、串行控制和审校入口。"""
    settings = Settings.from_env()
    serve_ui(settings, host=host, port=port, open_browser=not no_open)


@app.command()
def probe(job_id: str) -> None:
    """使用 ffprobe 记录媒体轨道和容器信息。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(lambda: probe_stage(repository.load(job_id), orchestrator, settings))
    typer.echo(job.status.value)


@app.command()
def extract(job_id: str) -> None:
    """提取 48kHz 源音频和 16kHz 单声道 ASR 音频。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(lambda: extract_stage(repository.load(job_id), orchestrator, settings))
    typer.echo(job.artifacts["audio_asr_16k"])


@app.command()
def transcribe(job_id: str) -> None:
    """使用 whisper.cpp 转写并生成 SRT、JSON 和 JSONL。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(lambda: transcribe_stage(repository.load(job_id), orchestrator, settings))
    typer.echo(job.status.value)
    typer.echo(job.artifacts["transcript_segments"])


@app.command()
def translate(
    job_id: str,
    backend: Annotated[
        str, typer.Option(help="manual 或 local-openai")
    ] = "manual",
) -> None:
    """生成中文翻译草稿；所有后端均须人工审校后才能进入配音。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(
        lambda: translate_job(
            repository.load(job_id),
            repository,
            orchestrator,
            settings,
            backend=backend,
        )
    )
    typer.echo(job.artifacts["translation_draft"])


@app.command("export-review")
def export_review(
    job_id: str,
    stage: Annotated[str, typer.Option(help="transcript 或 translation")],
    output: Annotated[Path | None, typer.Option(resolve_path=True)] = None,
) -> None:
    """导出可用表格软件编辑的 UTF-8 TSV 审校表。"""
    _, repository, _ = _context()
    job = repository.load(job_id)
    destination = output or repository.job_dir(job_id) / f"{stage}/review.tsv"
    typer.echo(export_review_file(job, repository, stage, destination))


@app.command("import-review")
def import_review(
    job_id: str,
    review_file: Annotated[
        Path, typer.Argument(exists=True, file_okay=True, dir_okay=False, resolve_path=True)
    ],
    stage: Annotated[str, typer.Option(help="transcript 或 translation")],
) -> None:
    """导入审校表；严格验证 ID 和时间码，写入不可覆盖的 approved 文件。"""
    _, repository, _ = _context()
    job = repository.load(job_id)
    typer.echo(import_review_file(job, repository, stage, review_file))


@app.command("select-voice")
def select_voice(
    job_id: str,
    start_ms: Annotated[int, typer.Option(min=0)],
    end_ms: Annotated[int, typer.Option(min=1)],
    ref_text: Annotated[str, typer.Option(help="与参考音逐字一致的文字")],
    authorization: Annotated[
        str, typer.Option(help="self、explicit、licensed 或 synthetic")
    ],
    speaker: Annotated[str, typer.Option()] = "spk-01",
) -> None:
    """截取 3–8 秒授权音色参考，并记录来源和授权类型。"""
    settings, repository, orchestrator = _context()
    job = repository.load(job_id)
    reference = _cancellable(
        lambda: select_voice_reference(
            job,
            repository,
            orchestrator,
            settings,
            speaker=speaker,
            start_ms=start_ms,
            end_ms=end_ms,
            ref_text=ref_text,
            authorization=authorization,
        )
    )
    typer.echo(reference.audio_path)


@app.command("voice-eval-create")
def voice_eval_create(
    spec: Annotated[
        Path, typer.Argument(exists=True, file_okay=True, dir_okay=False, resolve_path=True)
    ],
    output: Annotated[Path, typer.Argument(resolve_path=True)],
    seed: Annotated[int | None, typer.Option(help="可选的可复现随机种子")] = None,
) -> None:
    """创建离线匿名 A/B 音色盲评包和独立私钥。"""
    settings = Settings.from_env()
    if not settings.ffmpeg:
        raise RuntimeError("ffmpeg is required to loudness-normalize blind evaluation audio")
    for path in create_voice_evaluation(spec, output, seed=seed, ffmpeg=settings.ffmpeg):
        typer.echo(path)


@app.command("voice-eval-score")
def voice_eval_score(
    evaluation_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, resolve_path=True)],
    scorecards: Annotated[
        list[Path], typer.Option("--scorecard", exists=True, file_okay=True, dir_okay=False)
    ],
    minimum_evaluators: Annotated[int, typer.Option(min=1)] = 3,
) -> None:
    """导入一份或多份评分表，解盲后统计门槛结果。"""
    report = score_voice_evaluation(
        evaluation_dir,
        scorecards,
        minimum_evaluators=minimum_evaluators,
    )
    path = write_voice_evaluation_report(evaluation_dir, report)
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    typer.echo(path)
    typer.echo(path.with_suffix(".md"))


@app.command("translation-eval-create")
def translation_eval_create(
    spec: Annotated[
        Path, typer.Argument(exists=True, file_okay=True, dir_okay=False, resolve_path=True)
    ],
    output: Annotated[Path, typer.Argument(resolve_path=True)],
    seed: Annotated[int | None, typer.Option(help="可选的可复现随机种子")] = None,
) -> None:
    """创建离线匿名 A/B 翻译评测包和独立私钥。"""
    settings = Settings.from_env()
    if not settings.ffmpeg:
        raise RuntimeError("ffmpeg is required for translation evaluation audio")
    for path in create_translation_evaluation(
        spec,
        output,
        seed=seed,
        ffmpeg=settings.ffmpeg,
    ):
        typer.echo(path)


@app.command("translation-eval-score")
def translation_eval_score(
    evaluation_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, resolve_path=True)],
    scorecards: Annotated[
        list[Path], typer.Option("--scorecard", exists=True, file_okay=True, dir_okay=False)
    ],
    minimum_evaluators: Annotated[int, typer.Option(min=1)] = 3,
) -> None:
    """导入翻译评分表，解盲并按语言汇总候选准入结果。"""
    result = score_translation_evaluation(
        evaluation_dir,
        scorecards,
        minimum_evaluators=minimum_evaluators,
    )
    paths = write_translation_evaluation_report(evaluation_dir, result)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    for path in paths:
        typer.echo(path)


@app.command()
def synthesize(
    job_id: str,
    backend: Annotated[str, typer.Option(help="system 或 qwen")] = "system",
    voice: Annotated[str, typer.Option(help="macOS 中文音色名称")] = "Tingting",
    rate: Annotated[int, typer.Option(min=80, max=300, help="系统音色每分钟词数")] = 160,
    speaker: Annotated[
        str | None,
        typer.Option(help="可选；强制所有句子使用指定说话人参考音"),
    ] = None,
) -> None:
    """逐句生成中文配音；Qwen 默认按句段说话人路由授权参考音。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(
        lambda: synthesize_job(
            repository.load(job_id),
            repository,
            orchestrator,
            settings,
            backend=backend,
            voice=voice,
            rate=rate,
            speaker=speaker,
        )
    )
    typer.echo(job.artifacts["voiced_segments"])


@app.command()
def align(job_id: str) -> None:
    """逐句执行安全倍率检查，并拼接到原时间轴。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(
        lambda: align_job(repository.load(job_id), repository, orchestrator, settings)
    )
    typer.echo(job.artifacts["aligned_audio"])


@app.command()
def render(job_id: str) -> None:
    """生成独立 SRT、软字幕版本和中文字幕压制版本。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(
        lambda: render_job(repository.load(job_id), repository, orchestrator, settings)
    )
    typer.echo(job.artifacts["render_hardsub"])


@app.command()
def qc(job_id: str) -> None:
    """检查时长、响度、峰值并抽取五个字幕画面。"""
    settings, repository, orchestrator = _context()
    report = _cancellable(
        lambda: quality_control(repository.load(job_id), repository, orchestrator, settings)
    )
    typer.echo(report.model_dump_json(indent=2))
    if not report.passed:
        raise typer.Exit(2)


@app.command()
def resume(
    job_id: str,
    backend: Annotated[str, typer.Option(help="system 或 qwen")] = "system",
    translation_backend: Annotated[
        str, typer.Option("--translation-backend", help="manual 或 local-openai")
    ] = "manual",
    voice: Annotated[str, typer.Option()] = "Tingting",
    rate: Annotated[int, typer.Option(min=80, max=300)] = 160,
    clear_cancel: Annotated[
        bool, typer.Option("--clear-cancel", help="清除取消标记后继续")
    ] = False,
) -> None:
    """从最后一个完整产物继续；遇到人工审校节点会安全暂停。"""
    settings, repository, orchestrator = _context()
    job = repository.load(job_id)
    if clear_cancel:
        orchestrator.clear_cancel(job)
        job = repository.load(job_id)
    job = _cancellable(
        lambda: resume_job(
            job,
            repository,
            orchestrator,
            settings,
            backend=backend,
            translation_backend=translation_backend,
            voice=voice,
            rate=rate,
        )
    )
    typer.echo(job.status.value)


@app.command("run")
def run_until(
    job_id: str,
    until: Annotated[str | None, typer.Option(help="目标任务状态")] = None,
    backend: Annotated[str, typer.Option(help="system 或 qwen")] = "system",
    translation_backend: Annotated[
        str, typer.Option("--translation-backend", help="manual 或 local-openai")
    ] = "manual",
    voice: Annotated[str, typer.Option()] = "Tingting",
    rate: Annotated[int, typer.Option(min=80, max=300)] = 160,
    clear_cancel: Annotated[
        bool, typer.Option("--clear-cancel", help="清除取消标记后继续")
    ] = False,
) -> None:
    """连续执行可自动运行的阶段，人工审校节点不会被跳过。"""
    try:
        target = JobStatus(until) if until else None
    except ValueError as exc:
        raise typer.BadParameter(f"unknown target status: {until}") from exc
    settings, repository, orchestrator = _context()
    job = repository.load(job_id)
    if clear_cancel:
        orchestrator.clear_cancel(job)
        job = repository.load(job_id)
    job = _cancellable(
        lambda: resume_job(
            job,
            repository,
            orchestrator,
            settings,
            backend=backend,
            translation_backend=translation_backend,
            voice=voice,
            rate=rate,
            until=target,
        )
    )
    typer.echo(job.status.value)


@app.command()
def cancel(job_id: str) -> None:
    """请求取消任务；正在运行的 Whisper、Qwen 或 FFmpeg 会被终止。"""
    _, repository, orchestrator = _context()
    job = repository.load(job_id)
    path = orchestrator.request_cancel(job)
    typer.echo(f"cancelled\t{job_id}\t{path}")


@app.command()
def uncancel(job_id: str) -> None:
    """清除取消标记并恢复取消前状态，但不自动执行任务。"""
    _, repository, orchestrator = _context()
    job = repository.load(job_id)
    orchestrator.clear_cancel(job)
    typer.echo(repository.load(job_id).status.value)


@app.command()
def rerun(
    job_id: str,
    stage: Annotated[str, typer.Option(help="要重新运行的阶段")],
    backend: Annotated[str, typer.Option(help="system 或 qwen")] = "system",
    translation_backend: Annotated[
        str, typer.Option("--translation-backend", help="manual 或 local-openai")
    ] = "manual",
    voice: Annotated[str, typer.Option()] = "Tingting",
    rate: Annotated[int, typer.Option(min=80, max=300)] = 160,
) -> None:
    """重新运行指定阶段，保留其他已确认数据。"""
    settings, repository, orchestrator = _context()
    job = _cancellable(
        lambda: rerun_stage(
            repository.load(job_id),
            stage,
            repository,
            orchestrator,
            settings,
            backend=backend,
            translation_backend=translation_backend,
            voice=voice,
            rate=rate,
        )
    )
    typer.echo(job.status.value)


@app.command()
def clean(
    job_id: str,
    generated_only: Annotated[bool, typer.Option("--generated-only")] = False,
    yes: Annotated[bool, typer.Option("--yes", help="确认删除可再生成产物")] = False,
) -> None:
    """只清除可重新生成的配音、对齐、渲染与 QC 产物。"""
    if not generated_only:
        raise typer.BadParameter("v0.1 only supports --generated-only")
    if not yes:
        raise typer.BadParameter("add --yes after checking the job ID")
    _, repository, _ = _context()
    job = repository.load(job_id)
    clean_generated(job, repository)
    typer.echo("translation_review")


@app.command()
def report(job_id: str) -> None:
    """生成机器可读 JSON 与 Markdown 任务总结。"""
    _, repository, _ = _context()
    paths = write_report(repository.load(job_id), repository)
    for path in paths:
        typer.echo(path)


if __name__ == "__main__":
    app()

