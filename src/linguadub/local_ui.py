from __future__ import annotations

import json
import mimetypes
import re
import secrets
import socket
import tempfile
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from linguadub.domain.job import Job, JobStatus
from linguadub.domain.voice import VoiceReference
from linguadub.job_service import initialize_job
from linguadub.job_status import build_job_status
from linguadub.orchestrator import Orchestrator
from linguadub.repository import JobRepository
from linguadub.review import SPEAKER_PATTERN, export_review, import_review, load_segments
from linguadub.settings import Settings
from linguadub.voice_reference import select_voice_reference
from linguadub.workflow import resume

JOB_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
MAX_REQUEST_BYTES = 5 * 1024 * 1024
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
VOICE_AUTHORIZATIONS = {"self", "explicit", "licensed", "synthetic"}


def validate_ui_host(host: str) -> str:
    normalized = host.strip().lower()
    if normalized not in LOOPBACK_HOSTS:
        raise ValueError("local UI host must be a loopback address: 127.0.0.1, localhost, or ::1")
    return normalized


class UIState:
    def __init__(self, repository: JobRepository, token: str):
        self.repository = repository
        self.orchestrator = Orchestrator(repository)
        self.token = token
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="linguadub-ui")
        self.lock = threading.Lock()
        self.actions: dict[str, dict[str, Any]] = {}

    def action(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            value = self.actions.get(job_id)
            return dict(value) if value else None

    def start_resume(self, job_id: str, options: dict[str, Any]) -> None:
        with self.lock:
            current = self.actions.get(job_id)
            if current and current.get("status") in {"queued", "running"}:
                raise RuntimeError(f"job {job_id} already has a queued or running UI action")
            self.actions[job_id] = {"name": "resume", "status": "queued", "error": None}
        self.executor.submit(self._run_resume, job_id, options)

    def _run_resume(self, job_id: str, options: dict[str, Any]) -> None:
        with self.lock:
            self.actions[job_id] = {"name": "resume", "status": "running", "error": None}
        try:
            job = self.repository.load(job_id)
            if options["clear_cancel"]:
                self.orchestrator.clear_cancel(job)
                job = self.repository.load(job_id)
            resume(
                job,
                self.repository,
                self.orchestrator,
                self.repository.settings,
                backend=options["backend"],
                translation_backend=options["translation_backend"],
                voice=options["voice"],
                rate=options["rate"],
            )
        except Exception as exc:  # noqa: BLE001 - 后台任务必须记录所有失败并释放队列状态。
            with self.lock:
                self.actions[job_id] = {
                    "name": "resume",
                    "status": "failed",
                    "error": str(exc),
                }
        else:
            with self.lock:
                self.actions[job_id] = {
                    "name": "resume",
                    "status": "completed",
                    "error": None,
                }

    def start_voice_reference(self, job_id: str, options: dict[str, Any]) -> None:
        with self.lock:
            current = self.actions.get(job_id)
            if current and current.get("status") in {"queued", "running"}:
                raise RuntimeError(f"job {job_id} already has a queued or running UI action")
            self.actions[job_id] = {
                "name": "voice_reference",
                "status": "queued",
                "error": None,
            }
        self.executor.submit(self._run_voice_reference, job_id, options)

    def _run_voice_reference(self, job_id: str, options: dict[str, Any]) -> None:
        with self.lock:
            self.actions[job_id] = {
                "name": "voice_reference",
                "status": "running",
                "error": None,
            }
        try:
            job = self.repository.load(job_id)
            select_voice_reference(
                job,
                self.repository,
                self.orchestrator,
                self.repository.settings,
                **options,
            )
        except Exception as exc:  # noqa: BLE001 - 后台任务必须记录所有失败并释放队列状态。
            with self.lock:
                self.actions[job_id] = {
                    "name": "voice_reference",
                    "status": "failed",
                    "error": str(exc),
                }
        else:
            with self.lock:
                self.actions[job_id] = {
                    "name": "voice_reference",
                    "status": "completed",
                    "error": None,
                }

    def clear_cancel(self, job_id: str) -> Job:
        with self.lock:
            current = self.actions.get(job_id)
            if current and current.get("status") in {"queued", "running"}:
                raise RuntimeError(
                    f"job {job_id} still has a queued or running UI action"
                )
            job = self.repository.load(job_id)
            self.orchestrator.clear_cancel(job)
            return self.repository.load(job_id)


class LocalUIServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        state: UIState,
        *,
        ipv6: bool = False,
    ):
        if ipv6:
            self.address_family = socket.AF_INET6
        self.ui_state = state
        super().__init__(server_address, LocalUIHandler)

    def server_close(self) -> None:
        super().server_close()
        self.ui_state.executor.shutdown(wait=False, cancel_futures=True)


class LocalUIHandler(BaseHTTPRequestHandler):
    server: LocalUIServer

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def do_GET(self) -> None:
        try:
            self._handle_get()
        except PermissionError as exc:
            self._json_error(HTTPStatus.FORBIDDEN, str(exc))
        except FileNotFoundError as exc:
            self._json_error(HTTPStatus.NOT_FOUND, str(exc))
        except Exception as exc:  # noqa: BLE001 - HTTP 边界统一转为受控 JSON 错误。
            self._json_error(HTTPStatus.BAD_REQUEST, str(exc))

    def do_POST(self) -> None:
        try:
            self._require_token_header()
            self._require_local_origin()
            self._handle_post()
        except PermissionError as exc:
            self._json_error(HTTPStatus.FORBIDDEN, str(exc))
        except FileNotFoundError as exc:
            self._json_error(HTTPStatus.NOT_FOUND, str(exc))
        except Exception as exc:  # noqa: BLE001 - HTTP 边界统一转为受控 JSON 错误。
            self._json_error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_get(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path == "/":
            supplied = parse_qs(parsed.query).get("token", [""])[0]
            if not secrets.compare_digest(supplied, self.server.ui_state.token):
                raise PermissionError("valid session token required")
            self._html_response(render_ui_html(self.server.ui_state.token))
            return
        media_match = re.fullmatch(
            r"/api/jobs/([^/]+)/media/([A-Za-z0-9._-]+)", parsed.path
        )
        if media_match:
            self._require_token_query_or_header(parsed.query)
            job_id = self._job_id(media_match.group(1))
            key = media_match.group(2)
            job = self.server.ui_state.repository.load(job_id)
            path = _registered_media_path(job, self.server.ui_state.repository, key)
            self._file_response(path)
            return
        self._require_token_header()
        if parsed.path == "/api/jobs":
            rows = []
            for row in self.server.ui_state.repository.list():
                payload = {
                    key: row[key] for key in ("id", "title", "status", "updated_at")
                }
                payload["ui_action"] = self.server.ui_state.action(row["id"])
                rows.append(payload)
            self._json_response({"jobs": rows})
            return
        match = re.fullmatch(r"/api/jobs/([^/]+)", parsed.path)
        if match:
            job_id = self._job_id(match.group(1))
            job = self.server.ui_state.repository.load(job_id)
            payload = build_job_status(job, self.server.ui_state.repository)
            payload["artifacts"] = sorted(job.artifacts)
            payload["source"] = {
                "name": job.source_path.name,
                "size_bytes": job.source.size_bytes,
                "language": job.source_language,
            }
            payload["media"] = _job_media(job, self.server.ui_state.repository)
            payload["voice_references"] = _voice_references(
                job, self.server.ui_state.repository
            )
            payload["cancellation"] = _cancellation_info(
                job, self.server.ui_state.repository
            )
            payload["synthesis_summary"] = _synthesis_summary(
                job, self.server.ui_state.repository
            )
            payload["suggested_next_step"] = _suggested_next_step(
                job, self.server.ui_state.repository
            )
            payload["stages"] = {
                name: record.model_dump(mode="json") for name, record in job.stages.items()
            }
            payload["ui_action"] = self.server.ui_state.action(job_id)
            self._json_response(payload)
            return
        match = re.fullmatch(r"/api/jobs/([^/]+)/review/(transcript|translation)", parsed.path)
        if match:
            job_id = self._job_id(match.group(1))
            stage = match.group(2)
            repository = self.server.ui_state.repository
            job = repository.load(job_id)
            with tempfile.TemporaryDirectory(dir=repository.job_dir(job_id) / "logs") as temp:
                path = export_review(job, repository, stage, Path(temp) / "review.tsv")
                content = path.read_bytes()
            self._bytes_response(
                content,
                "text/tab-separated-values; charset=utf-8",
                f'{stage}-review.tsv',
            )
            return
        self._json_error(HTTPStatus.NOT_FOUND, "endpoint not found")

    def _handle_post(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path == "/api/jobs":
            payload = self._read_json()
            video_path = payload.get("video_path")
            language = payload.get("language")
            title = payload.get("title")
            if not isinstance(video_path, str) or not isinstance(language, str):
                raise TypeError("video_path and language must be text")
            if title is not None and not isinstance(title, str):
                raise TypeError("title must be text or null")
            repository = self.server.ui_state.repository
            job = initialize_job(
                Path(video_path),
                language,
                title,
                repository,
                repository.settings,
            )
            self._json_response(
                {"status": "created", "job_id": job.id},
                status=HTTPStatus.CREATED,
            )
            return
        match = re.fullmatch(
            r"/api/jobs/([^/]+)/(resume|cancel|uncancel|review|voice-reference)",
            parsed.path,
        )
        if not match:
            self._json_error(HTTPStatus.NOT_FOUND, "endpoint not found")
            return
        job_id = self._job_id(match.group(1))
        action = match.group(2)
        repository = self.server.ui_state.repository
        job = repository.load(job_id)
        payload = self._read_json()
        if action == "cancel":
            path = self.server.ui_state.orchestrator.request_cancel(job)
            previous_status = path.read_text(encoding="utf-8").strip()
            self._json_response(
                {
                    "status": "cancelled",
                    "marker": path.name,
                    "previous_status": previous_status,
                }
            )
            return
        if action == "uncancel":
            restored = self.server.ui_state.clear_cancel(job_id)
            self._json_response(
                {"status": "cancellation_cleared", "restored_status": restored.status.value}
            )
            return
        if action == "resume":
            options = _resume_options(payload)
            self.server.ui_state.start_resume(job_id, options)
            self._json_response({"status": "queued"}, status=HTTPStatus.ACCEPTED)
            return
        if action == "voice-reference":
            options = _voice_reference_options(payload)
            self.server.ui_state.start_voice_reference(job_id, options)
            self._json_response({"status": "queued"}, status=HTTPStatus.ACCEPTED)
            return
        stage = str(payload.get("stage", ""))
        content = payload.get("content")
        if stage not in {"transcript", "translation"} or not isinstance(content, str):
            raise ValueError("review import requires transcript/translation stage and TSV content")
        if len(content.encode("utf-8")) > MAX_REQUEST_BYTES:
            raise ValueError("review file exceeds 5 MiB")
        with tempfile.TemporaryDirectory(dir=repository.job_dir(job_id) / "logs") as temp:
            path = Path(temp) / "review.tsv"
            path.write_text(content, encoding="utf-8")
            approved = import_review(job, repository, stage, path)
        self._json_response({"status": "imported", "artifact": approved.name})

    def _job_id(self, raw: str) -> str:
        value = unquote(raw)
        if not JOB_ID_PATTERN.fullmatch(value):
            raise ValueError("invalid job ID")
        return value

    def _read_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise ValueError("request body exceeds 5 MiB")
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Content-Type must be application/json")
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(payload, dict):
            raise TypeError("JSON request body must be an object")
        return payload

    def _require_token_header(self) -> None:
        supplied = self.headers.get("X-LinguaDub-Token", "")
        if not secrets.compare_digest(supplied, self.server.ui_state.token):
            raise PermissionError("valid session token required")

    def _require_token_query_or_header(self, query: str) -> None:
        supplied = self.headers.get("X-LinguaDub-Token", "")
        if not supplied:
            supplied = parse_qs(query).get("token", [""])[0]
        if not secrets.compare_digest(supplied, self.server.ui_state.token):
            raise PermissionError("valid session token required")

    def _require_local_origin(self) -> None:
        origin = self.headers.get("Origin")
        if not origin:
            return
        parsed = urlsplit(origin)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "http" or host not in LOOPBACK_HOSTS:
            raise PermissionError("non-local Origin is not allowed")

    def _security_headers(self, content_type: str) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )

    def _json_response(self, payload: dict[str, Any], *, status: int = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._security_headers("application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json_error(self, status: int, message: str) -> None:
        if self.wfile.closed:
            return
        self._json_response({"error": message}, status=status)

    def _html_response(self, content: str) -> None:
        data = content.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self._security_headers("text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _bytes_response(self, content: bytes, content_type: str, filename: str) -> None:
        self.send_response(HTTPStatus.OK)
        self._security_headers(content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _file_response(self, path: Path) -> None:
        size = path.stat().st_size
        start, end = 0, size - 1
        partial = False
        range_header = self.headers.get("Range")
        if range_header:
            start, end = _parse_byte_range(range_header, size)
            partial = True
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        inline = mime.startswith(("audio/", "video/"))
        self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
        self._security_headers(mime if inline else "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header(
            "Content-Disposition",
            f'{"inline" if inline else "attachment"}; filename="{path.name}"',
        )
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = end - start + 1
            while remaining:
                chunk = handle.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def _registered_media_path(
    job: Job,
    repository: JobRepository,
    key: str,
) -> Path:
    if key == "source":
        path = job.source_path.expanduser().resolve()
    else:
        raw = job.artifacts.get(key)
        if raw is None:
            raise FileNotFoundError(f"artifact not registered: {key}")
        path = Path(raw).expanduser().resolve()
        root = repository.job_dir(job.id).resolve()
        if path != root and root not in path.parents:
            raise PermissionError("artifact path is outside the job directory")
    if not path.is_file():
        raise FileNotFoundError(f"media file not found: {key}")
    return path


def _job_media(job: Job, repository: JobRepository) -> list[dict[str, Any]]:
    media: list[dict[str, Any]] = []
    for key in ("source", *job.artifacts):
        try:
            path = _registered_media_path(job, repository, key)
        except (FileNotFoundError, PermissionError):
            continue
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        media.append(
            {
                "key": key,
                "name": path.name,
                "mime": mime,
                "size_bytes": path.stat().st_size,
                "previewable": mime.startswith(("audio/", "video/")),
            }
        )
    return media


def _voice_references(job: Job, repository: JobRepository) -> list[dict[str, Any]]:
    references: list[dict[str, Any]] = []
    prefix = "voice_reference_"
    for key in sorted(job.artifacts):
        if not key.startswith(prefix) or key.startswith("voice_reference_audio_"):
            continue
        speaker = key.removeprefix(prefix)
        try:
            manifest = _registered_media_path(job, repository, key)
            reference = VoiceReference.model_validate_json(
                manifest.read_text(encoding="utf-8")
            )
        except (OSError, ValueError, FileNotFoundError, PermissionError):
            references.append(
                {
                    "speaker": speaker,
                    "valid": False,
                    "error": "音色参考清单无效或不可读",
                    "audio_key": None,
                }
            )
            continue
        audio_key = f"voice_reference_audio_{speaker}"
        try:
            registered_audio = _registered_media_path(job, repository, audio_key)
            declared_audio = Path(reference.audio_path).expanduser().resolve()
            if registered_audio != declared_audio:
                audio_key = ""
        except (FileNotFoundError, PermissionError):
            audio_key = ""
        references.append(
            {
                "speaker": reference.speaker,
                "valid": True,
                "authorization": reference.authorization,
                "ref_text": reference.ref_text,
                "start_ms": reference.source_start_ms,
                "end_ms": reference.source_end_ms,
                "duration_ms": reference.source_end_ms - reference.source_start_ms,
                "audio_key": audio_key or None,
            }
        )
    return references


def _cancellation_info(job: Job, repository: JobRepository) -> dict[str, Any]:
    marker = repository.job_dir(job.id) / "CANCEL_REQUESTED"
    previous_status = None
    if marker.is_file():
        try:
            previous_status = marker.read_text(encoding="utf-8").strip() or None
        except OSError:
            previous_status = None
    return {
        "requested": marker.is_file(),
        "previous_status": previous_status,
        "recoverable": marker.is_file(),
    }


def _approved_speakers(job: Job, repository: JobRepository) -> list[str]:
    key = "translation_approved" if "translation_approved" in job.artifacts else "transcript_approved"
    if key not in job.artifacts:
        return []
    try:
        path = _registered_media_path(job, repository, key)
        return sorted({segment.speaker for segment in load_segments(path)})
    except (OSError, ValueError, FileNotFoundError, PermissionError):
        return []


def _synthesis_summary(job: Job, repository: JobRepository) -> dict[str, Any]:
    if "voiced_segments" not in job.artifacts:
        return {"available": False}
    try:
        path = _registered_media_path(job, repository, "voiced_segments")
        segments = load_segments(path)
    except (OSError, ValueError, FileNotFoundError, PermissionError):
        return {"available": False, "error": "配音句段清单无效或不可读"}
    backend_counts: dict[str, int] = {}
    fallback_reasons: set[str] = set()
    cer_values: list[float] = []
    qwen_passed = 0
    fallback_count = 0
    for segment in segments:
        backend = segment.tts_backend or "unknown"
        backend_counts[backend] = backend_counts.get(backend, 0) + 1
        if backend == "qwen3_base_8bit" and not segment.tts_fallback_reason:
            qwen_passed += 1
        if segment.tts_fallback_reason:
            fallback_count += 1
            reason, separator, detail = segment.tts_fallback_reason.partition(":")
            if (
                reason == "missing_voice_reference"
                and separator
                and SPEAKER_PATTERN.fullmatch(detail)
            ):
                fallback_reasons.add(f"{reason}:{detail}")
            elif reason == "qwen_cer" and separator:
                try:
                    fallback_reasons.add(f"{reason}:{float(detail):.4f}")
                except ValueError:
                    fallback_reasons.add(reason)
            elif reason in {"missing_voice_reference", "qwen_error"}:
                fallback_reasons.add(reason)
            else:
                fallback_reasons.add("unknown")
        if segment.cer is not None:
            cer_values.append(segment.cer)
    cer = None
    if cer_values:
        cer = {
            "mean": round(sum(cer_values) / len(cer_values), 4),
            "maximum": round(max(cer_values), 4),
        }
    return {
        "available": True,
        "segment_count": len(segments),
        "backend_counts": backend_counts,
        "qwen_passed": qwen_passed,
        "fallback_count": fallback_count,
        "fallback_reasons": sorted(fallback_reasons),
        "cer": cer,
    }


def _suggested_next_step(job: Job, repository: JobRepository) -> dict[str, Any]:
    cancellation = _cancellation_info(job, repository)
    if cancellation["requested"]:
        return {
            "code": "clear_cancel",
            "message": "先清除取消标记；清除后不会自动继续执行。",
        }
    if job.status == JobStatus.CANCELLED:
        return {
            "code": "cancelled_unrecoverable",
            "message": "任务已取消，但找不到可恢复的取消标记，请先检查任务目录。",
        }
    checks = (
        ("probe", "continue_probe", "点击“继续”检查媒体参数。"),
        ("audio_asr_16k", "continue_extract", "点击“继续”提取转写音频。"),
        ("transcript_segments", "continue_transcribe", "点击“继续”进行英语或日语转写。"),
    )
    for artifact, code, message in checks:
        if artifact not in job.artifacts:
            return {"code": code, "message": message}
    if "transcript_approved" not in job.artifacts:
        return {
            "code": "review_transcript",
            "message": "下载转写 TSV，校正文字和说话人后导入批准。",
        }
    if "translation_draft" not in job.artifacts:
        return {
            "code": "continue_translate",
            "message": "选择翻译后端并点击“继续”生成中文草稿。",
        }
    if "translation_approved" not in job.artifacts:
        return {
            "code": "review_translation",
            "message": "下载翻译 TSV，人工审校中文后导入批准。",
        }
    speakers = _approved_speakers(job, repository)
    referenced = {
        reference["speaker"]
        for reference in _voice_references(job, repository)
        if reference["valid"] and reference["audio_key"]
    }
    missing = [speaker for speaker in speakers if speaker not in referenced]
    if missing:
        return {
            "code": "voice_reference",
            "message": (
                "Qwen 配音前需为说话人配置授权音色参考："
                + "、".join(missing)
                + "。若使用 system 音色可直接继续。"
            ),
            "missing_speakers": missing,
        }
    remaining = (
        ("voiced_segments", "continue_synthesize", "选择 TTS 后端并点击“继续”生成中文配音。"),
        ("aligned_audio", "continue_align", "点击“继续”进行时间轴对齐。"),
        ("render_hardsub", "continue_render", "点击“继续”封装音轨并压制字幕。"),
        ("qc_report", "continue_qc", "点击“继续”完成响度、时长和抽帧 QC。"),
    )
    for artifact, code, message in remaining:
        if artifact not in job.artifacts:
            return {"code": code, "message": message}
    if job.status == JobStatus.QC_FAILED:
        return {
            "code": "inspect_qc",
            "message": "QC 未通过，请下载报告并检查失败项。",
        }
    synthesis = _synthesis_summary(job, repository)
    if synthesis.get("fallback_count", 0):
        return {
            "code": "inspect_tts_fallback",
            "message": (
                f"流程和 QC 已完成，但有 {synthesis['fallback_count']} 句回退到"
                "系统音色，请检查配音结果和回退原因。"
            ),
        }
    return {"code": "complete", "message": "流程已完成，可预览成品并查看 QC 报告。"}


def _parse_byte_range(value: str, size: int) -> tuple[int, int]:
    if size <= 0 or not value.startswith("bytes=") or "," in value:
        raise ValueError("invalid byte range")
    raw_start, separator, raw_end = value[6:].partition("-")
    if not separator:
        raise ValueError("invalid byte range")
    try:
        if not raw_start:
            suffix = int(raw_end)
            if suffix <= 0:
                raise ValueError("invalid byte range")
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(raw_start)
            end = int(raw_end) if raw_end else size - 1
    except ValueError as exc:
        raise ValueError("invalid byte range") from exc
    if start < 0 or start >= size or end < start:
        raise ValueError("invalid byte range")
    return start, min(end, size - 1)


def _resume_options(payload: dict[str, Any]) -> dict[str, Any]:
    backend = str(payload.get("backend", "system"))
    translation_backend = str(payload.get("translation_backend", "manual"))
    voice = str(payload.get("voice", "Tingting")).strip()
    rate = payload.get("rate", 160)
    if backend not in {"system", "qwen"}:
        raise ValueError("backend must be system or qwen")
    if translation_backend not in {"manual", "local-openai"}:
        raise ValueError("translation_backend must be manual or local-openai")
    if not voice or len(voice) > 64:
        raise ValueError("voice must contain 1-64 characters")
    if isinstance(rate, bool) or not isinstance(rate, int) or not 80 <= rate <= 300:
        raise ValueError("rate must be an integer from 80 to 300")
    return {
        "backend": backend,
        "translation_backend": translation_backend,
        "voice": voice,
        "rate": rate,
        "clear_cancel": bool(payload.get("clear_cancel", False)),
    }


def _voice_reference_options(payload: dict[str, Any]) -> dict[str, Any]:
    speaker = payload.get("speaker")
    ref_text = payload.get("ref_text")
    authorization = payload.get("authorization")
    start_ms = payload.get("start_ms")
    end_ms = payload.get("end_ms")
    if not isinstance(speaker, str) or not SPEAKER_PATTERN.fullmatch(speaker.strip()):
        raise ValueError(
            "speaker must contain 1-64 letters, numbers, dots, underscores, or hyphens"
        )
    if not isinstance(ref_text, str) or not ref_text.strip():
        raise ValueError("ref_text must be an exact non-empty transcript")
    if not isinstance(authorization, str) or authorization not in VOICE_AUTHORIZATIONS:
        raise ValueError("authorization must be self, explicit, licensed, or synthetic")
    if (
        isinstance(start_ms, bool)
        or not isinstance(start_ms, int)
        or isinstance(end_ms, bool)
        or not isinstance(end_ms, int)
    ):
        raise TypeError("start_ms and end_ms must be integers")
    if start_ms < 0 or not 3000 <= end_ms - start_ms <= 8000:
        raise ValueError("voice reference must be between 3 and 8 seconds")
    return {
        "speaker": speaker.strip(),
        "start_ms": start_ms,
        "end_ms": end_ms,
        "ref_text": ref_text.strip(),
        "authorization": authorization,
    }


def create_ui_server(
    settings: Settings,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    token: str | None = None,
) -> LocalUIServer:
    validated_host = validate_ui_host(host)
    if not 0 <= port <= 65535:
        raise ValueError("port must be from 0 to 65535")
    repository = JobRepository(settings)
    state = UIState(repository, token or secrets.token_urlsafe(32))
    return LocalUIServer(
        (validated_host, port),
        state,
        ipv6=validated_host == "::1",
    )


def serve_ui(
    settings: Settings,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> str:
    server = create_ui_server(settings, host=host, port=port)
    bound_host, bound_port = server.server_address[:2]
    display_host = f"[{bound_host}]" if ":" in bound_host else bound_host
    url = f"http://{display_host}:{bound_port}/?token={quote(server.ui_state.token)}"
    print(f"LinguaDub 本地界面：{url}")
    print("只监听本机回环地址；按 Ctrl-C 停止。")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return url


def render_ui_html(token: str) -> str:
    encoded_token = json.dumps(token)
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>LinguaDub 本地任务</title>
<style>body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:1100px;margin:auto;padding:24px;background:#f4f6f9;color:#172033}}button,select,input{{font:inherit;padding:7px}}button{{cursor:pointer}}.card{{background:white;margin:14px 0;padding:18px;border-radius:12px;box-shadow:0 2px 10px #0001}}.subcard{{border:1px solid #d7deea;border-radius:8px;padding:12px;margin:10px 0}}.row{{display:flex;gap:10px;flex-wrap:wrap;align-items:center}}.muted{{color:#64748b}}.notice{{background:#eef4ff;border-left:4px solid #155eef;padding:10px 12px}}.error{{color:#b91c1c;white-space:pre-wrap}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:7px;border-bottom:1px solid #ddd}}a{{color:#155eef}}video,audio{{width:min(100%,760px);display:block;margin:8px 0}}</style></head>
<body><h1>LinguaDub 本地任务</h1><p class="muted">数据只从本机任务目录读取。模型阶段串行执行。</p><div id="message" class="error"></div><div class="card"><h2>新建任务</h2><div class="row"><label>视频绝对路径 <input id="new-video" size="48" placeholder="/Users/.../video.mp4"></label><label>语言 <select id="new-language"><option value="en">英语</option><option value="ja">日语</option></select></label><label>标题 <input id="new-title" placeholder="可选"></label><button onclick="createJob()">创建</button></div><p class="muted">不上传或复制源视频，只记录路径、大小和 SHA-256。</p></div><div id="jobs"></div><div id="detail"></div>
<script>const token={encoded_token};history.replaceState(null,'','/');const headers={{'X-LinguaDub-Token':token}};
function esc(v){{return String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));}}
function mediaUrl(id,key){{return `/api/jobs/${{id}}/media/${{encodeURIComponent(key)}}?token=${{encodeURIComponent(token)}}`;}}
async function api(path,options={{}}){{options.headers={{...headers,...(options.headers||{{}})}};const response=await fetch(path,options);const data=await response.json();if(!response.ok)throw new Error(data.error||`HTTP ${{response.status}}`);return data;}}
async function loadJobs(){{try{{const data=await api('/api/jobs');document.getElementById('jobs').innerHTML=`<div class="card"><h2>任务</h2><table><thead><tr><th>标题</th><th>状态</th><th>更新时间</th></tr></thead><tbody>${{data.jobs.map(job=>`<tr><td><a href="#" onclick="showJob('${{encodeURIComponent(job.id)}}');return false">${{esc(job.title)}}</a><br><small>${{esc(job.id)}}</small></td><td>${{esc(job.status)}}${{job.ui_action?` / ${{esc(job.ui_action.status)}}`:''}}</td><td>${{esc(job.updated_at)}}</td></tr>`).join('')}}</tbody></table></div>`;}}catch(error){{showError(error);}}}}
async function showJob(id){{try{{const job=await api(`/api/jobs/${{id}}`);const stages=Object.entries(job.stages).map(([name,value])=>`<li>${{esc(name)}}：${{esc(value.status)}} ${{value.elapsed_seconds??''}}s</li>`).join('');const media=job.media.map(item=>{{const url=mediaUrl(id,item.key);if(item.previewable&&item.mime.startsWith('video/'))return `<div><strong>${{esc(item.key)}}</strong><video controls preload="metadata" src="${{url}}"></video></div>`;if(item.previewable&&item.mime.startsWith('audio/'))return `<div><strong>${{esc(item.key)}}</strong><audio controls preload="metadata" src="${{url}}"></audio></div>`;return `<p><a href="${{url}}">下载 ${{esc(item.key)}} · ${{esc(item.name)}}</a></p>`;}}).join('');const references=job.voice_references.map(ref=>{{if(!ref.valid)return `<div class="subcard error">${{esc(ref.speaker)}}：${{esc(ref.error)}}</div>`;const audio=ref.audio_key?`<audio controls preload="metadata" src="${{mediaUrl(id,ref.audio_key)}}"></audio>`:'<p class="error">参考音频未登记或已丢失</p>';return `<div class="subcard"><strong>${{esc(ref.speaker)}}</strong> · ${{esc(ref.authorization)}} · ${{(ref.duration_ms/1000).toFixed(1)}} 秒<p>${{esc(ref.ref_text)}}</p>${{audio}}</div>`;}}).join('');const synthesis=job.synthesis_summary.available?`<h3>配音结果</h3><div class="subcard"><p>句段：${{job.synthesis_summary.segment_count}}；Qwen 通过：${{job.synthesis_summary.qwen_passed}}；系统音色回退：${{job.synthesis_summary.fallback_count}}</p><p>后端：${{Object.entries(job.synthesis_summary.backend_counts).map(([name,count])=>`${{esc(name)}} × ${{count}}`).join('、')}}${{job.synthesis_summary.cer?`；CER 均值 ${{job.synthesis_summary.cer.mean.toFixed(4)}} / 最大 ${{job.synthesis_summary.cer.maximum.toFixed(4)}}`:''}}</p>${{job.synthesis_summary.fallback_count?`<p class="error">回退原因：${{job.synthesis_summary.fallback_reasons.map(esc).join('、')}}</p>`:''}}</div>`:job.synthesis_summary.error?`<p class="error">${{esc(job.synthesis_summary.error)}}</p>`:'';const defaultSpeaker=job.suggested_next_step.missing_speakers?.[0]||'spk-01';const cancellation=job.cancellation.requested?`<p class="notice">取消前状态：<strong>${{esc(job.cancellation.previous_status||'未知')}}</strong> <button onclick="uncancelJob('${{id}}')">清除取消标记</button><br><small>只恢复状态，不会自动继续执行。</small></p>`:'';document.getElementById('detail').innerHTML=`<div class="card"><h2>${{esc(job.title)}}</h2><p>状态：<strong>${{esc(job.status)}}</strong>；当前阶段：${{esc(job.active_stage||'—')}}</p><p class="notice"><strong>建议下一步：</strong>${{esc(job.suggested_next_step.message)}}</p>${{cancellation}}<p>源文件：${{esc(job.source.name)}}；语言：${{esc(job.source.language)}}；大小：${{(job.source.size_bytes/1048576).toFixed(1)}} MiB</p><p>任务目录：${{(job.job_size_bytes/1048576).toFixed(1)}} MiB；内存空闲：${{job.resources.memory_free_percent??'—'}}%；swap：${{job.resources.swap_used_bytes==null?'—':(job.resources.swap_used_bytes/1073741824).toFixed(2)+' GiB'}}</p><div class="row"><label>TTS <select id="tts"><option>system</option><option>qwen</option></select></label><label>翻译 <select id="translation"><option>manual</option><option>local-openai</option></select></label><label>音色 <input id="voice" value="Tingting"></label><label>语速 <input id="rate" type="number" min="80" max="300" value="160"></label><button onclick="resumeJob('${{id}}')">继续</button><button onclick="cancelJob('${{id}}')">取消</button></div>${{synthesis}}<h3>人工审校</h3><div class="row"><button onclick="downloadReview('${{id}}','transcript')">下载转写 TSV</button><button onclick="downloadReview('${{id}}','translation')">下载翻译 TSV</button><label>导入阶段 <select id="review-stage"><option>transcript</option><option>translation</option></select></label><input id="review-file" type="file" accept=".tsv,text/tab-separated-values"><button onclick="importReview('${{id}}')">导入审校 TSV</button></div><h3>授权音色参考</h3>${{references||'<p>尚未配置。Qwen 需要每个说话人各一段授权参考音。</p>'}}<div class="row"><label>说话人 <input id="ref-speaker" value="${{esc(defaultSpeaker)}}" size="10"></label><label>开始 ms <input id="ref-start" type="number" min="0" value="0"></label><label>结束 ms <input id="ref-end" type="number" min="3000" value="5000"></label><label>授权 <select id="ref-authorization"><option value="self">本人</option><option value="explicit">明确授权</option><option value="licensed">许可材料</option><option value="synthetic">合成音色</option></select></label><label>逐字原文 <input id="ref-text" size="36" placeholder="必须与参考音一致"></label><button onclick="selectVoiceReference('${{id}}')">截取参考音</button></div><p class="muted">时长必须为 3–8 秒；只能使用本人、明确授权、许可或合成音色。</p><h3>媒体与产物</h3>${{media||'<p>暂无可用媒体</p>'}}<h3>阶段</h3><ul>${{stages||'<li>尚无阶段记录</li>'}}</ul><p>产物键：${{job.artifacts.map(esc).join('、')||'无'}}</p><p>界面动作：${{esc(job.ui_action?.name||'—')}} / ${{esc(job.ui_action?.status||'—')}}</p><p class="error">${{esc(job.ui_action?.error||'')}}</p></div>`;}}catch(error){{showError(error);}}}}
async function createJob(){{try{{const payload={{video_path:document.getElementById('new-video').value,language:document.getElementById('new-language').value,title:document.getElementById('new-title').value||null}};const result=await api('/api/jobs',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(payload)}});await loadJobs();await showJob(encodeURIComponent(result.job_id));}}catch(error){{showError(error);}}}}
async function resumeJob(id){{try{{await api(`/api/jobs/${{id}}/resume`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{backend:document.getElementById('tts').value,translation_backend:document.getElementById('translation').value,voice:document.getElementById('voice').value,rate:Number(document.getElementById('rate').value)}})}});setTimeout(()=>showJob(id),500);}}catch(error){{showError(error);}}}}
async function cancelJob(id){{try{{await api(`/api/jobs/${{id}}/cancel`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:'{{}}'}});await showJob(id);}}catch(error){{showError(error);}}}}
async function uncancelJob(id){{try{{await api(`/api/jobs/${{id}}/uncancel`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:'{{}}'}});await showJob(id);await loadJobs();}}catch(error){{showError(error);}}}}
async function selectVoiceReference(id){{try{{const payload={{speaker:document.getElementById('ref-speaker').value,start_ms:Number(document.getElementById('ref-start').value),end_ms:Number(document.getElementById('ref-end').value),authorization:document.getElementById('ref-authorization').value,ref_text:document.getElementById('ref-text').value}};await api(`/api/jobs/${{id}}/voice-reference`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(payload)}});setTimeout(()=>showJob(id),500);}}catch(error){{showError(error);}}}}
async function downloadReview(id,stage){{try{{const response=await fetch(`/api/jobs/${{id}}/review/${{stage}}`,{{headers}});if(!response.ok)throw new Error((await response.json()).error);const blob=await response.blob();const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=`${{stage}}-review.tsv`;link.click();URL.revokeObjectURL(link.href);}}catch(error){{showError(error);}}}}
async function importReview(id){{try{{const file=document.getElementById('review-file').files[0];if(!file)throw new Error('请选择 TSV 文件');await api(`/api/jobs/${{id}}/review`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{stage:document.getElementById('review-stage').value,content:await file.text()}})}});await showJob(id);}}catch(error){{showError(error);}}}}
function showError(error){{document.getElementById('message').textContent=error.message||String(error);}}loadJobs();setInterval(loadJobs,5000);</script></body></html>"""
