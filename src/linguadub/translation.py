from __future__ import annotations

import json
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from linguadub.domain.job import Job, JobStatus
from linguadub.domain.segment import Segment
from linguadub.files import write_jsonl
from linguadub.orchestrator import Orchestrator
from linguadub.repository import JobRepository
from linguadub.review import load_segments
from linguadub.settings import Settings


def normalize_local_base_url(value: str) -> str:
    """校验并规范化只指向本机回环地址的 OpenAI-compatible 服务地址。"""
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("translation base URL must use http or https")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("translation base URL must not contain credentials, query, or fragment")
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("translation base URL must use a loopback host")
    if not parsed.port:
        raise ValueError("translation base URL must include an explicit port")
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _completion_url(base_url: str) -> str:
    base = normalize_local_base_url(base_url)
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    return f"{base}/v1/chat/completions"


def _parse_translations(content: str, expected_ids: set[str]) -> dict[str, str]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise RuntimeError("local translation response is not valid JSON") from exc
    rows = payload.get("translations") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise TypeError("local translation response must contain a translations list")
    translated: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("local translation item must be an object")
        segment_id = row.get("id")
        text = row.get("text")
        if not isinstance(segment_id, str) or not isinstance(text, str) or not text.strip():
            raise RuntimeError("local translation item requires a valid id and non-empty text")
        if segment_id in translated:
            raise RuntimeError("local translation response contains duplicate IDs")
        translated[segment_id] = text.strip()
    if set(translated) != expected_ids:
        raise RuntimeError("local translation IDs must exactly match transcript segment IDs")
    return translated


def _request_local_translation(
    segments: list[Segment],
    settings: Settings,
    orchestrator: Orchestrator,
    job: Job,
) -> dict[str, str]:
    if not settings.translation_base_url or not settings.translation_model:
        raise RuntimeError(
            "local-openai requires LINGUADUB_TRANSLATION_BASE_URL and "
            "LINGUADUB_TRANSLATION_MODEL"
        )
    endpoint = _completion_url(settings.translation_base_url)
    items = [
        {
            "id": segment.id,
            "text": segment.source_text_approved or segment.source_text_raw,
            "duration_ms": segment.end_ms - segment.start_ms,
        }
        for segment in segments
    ]
    user_content = json.dumps(
        {
            "source_language": job.source_language,
            "target_language": "zh-CN",
            "items": items,
        },
        ensure_ascii=False,
    )
    if settings.translation_disable_thinking:
        user_content += "\n/no_think"
    body = {
        "model": settings.translation_model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是字幕翻译器。把英语或日语逐条翻译为简体中文，保留专有名词、数字和语气，"
                    "并尽量适合原时长配音。只返回 JSON："
                    '{"translations":[{"id":"原ID","text":"中文"}]}。'
                ),
            },
            {
                "role": "user",
                "content": user_content,
            },
        ],
    }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    last_error: Exception | None = None
    for attempt in range(1, settings.translation_max_attempts + 1):
        orchestrator.check_cancelled(job)
        request = Request(
            endpoint,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=settings.translation_timeout_seconds) as response:
                response_payload = json.loads(response.read().decode("utf-8"))
            content = response_payload["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("local translation response content must be text")
            return _parse_translations(content, {segment.id for segment in segments})
        except HTTPError as exc:
            last_error = exc
            if exc.code not in {408, 429} and exc.code < 500:
                break
        except (
            URLError,
            TimeoutError,
            json.JSONDecodeError,
            KeyError,
            IndexError,
            RuntimeError,
            TypeError,
        ) as exc:
            last_error = exc
        if attempt < settings.translation_max_attempts:
            sleep(min(attempt, 2))
    raise RuntimeError(
        f"local translation failed after {settings.translation_max_attempts} attempt(s): {last_error}"
    ) from last_error


def translate(
    job: Job,
    repository: JobRepository,
    orchestrator: Orchestrator,
    settings: Settings,
    *,
    backend: str = "manual",
) -> Job:
    if backend not in {"manual", "local-openai"}:
        raise ValueError("translation backend must be manual or local-openai")
    source = Path(job.artifacts.get("transcript_approved", ""))
    if not source.is_file():
        raise RuntimeError("approve transcript before translation")
    segments = load_segments(source)
    with orchestrator.stage(job, "translate", JobStatus.TRANSLATION_REVIEW) as record:
        translated = (
            _request_local_translation(segments, settings, orchestrator, job)
            if backend == "local-openai"
            else {}
        )
        for segment in segments:
            segment.zh_text_draft = translated.get(segment.id)
            segment.zh_text_approved = None
            segment.status = "translation_draft"
        output = repository.job_dir(job.id) / "translation/translation.draft.jsonl"
        write_jsonl(output, segments)
        job.artifacts["translation_draft"] = str(output)
        job.artifacts.pop("translation_approved", None)
        record.outputs.append(str(output))
        record.metrics.update(
            {
                "backend": backend,
                "segment_count": len(segments),
                "translated_count": len(translated),
                "human_approval_required": True,
                "thinking_disabled": settings.translation_disable_thinking,
            }
        )
    return job
