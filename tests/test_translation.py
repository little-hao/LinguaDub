import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from linguadub.domain.job import Job, JobStatus, SourceFile
from linguadub.domain.segment import Segment
from linguadub.files import write_jsonl
from linguadub.orchestrator import Orchestrator
from linguadub.repository import JobRepository
from linguadub.review import export_review, load_segments
from linguadub.settings import Settings
from linguadub.translation import normalize_local_base_url, translate


def _job(tmp_path: Path, **setting_overrides):
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "db",
        minimum_free_bytes=1,
        **setting_overrides,
    )
    repository = JobRepository(settings)
    repository.create_layout("job-translation")
    job = Job(
        id="job-translation",
        title="Translation",
        source_language="ja",
        source=SourceFile(path="/tmp/input.mp4", sha256="a" * 64, size_bytes=1),
        status=JobStatus.TRANSCRIPT_REVIEW,
    )
    approved = repository.job_dir(job.id) / "transcript/transcript.approved.jsonl"
    write_jsonl(
        approved,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=1200,
                speaker="spk-a",
                source_lang="ja",
                source_text_raw="今日は",
                source_text_approved="今日は",
            ),
            Segment(
                id="seg-0002",
                start_ms=1200,
                end_ms=2500,
                speaker="spk-b",
                source_lang="ja",
                source_text_raw="テストです",
                source_text_approved="テストです",
            ),
        ],
    )
    job.artifacts["transcript_approved"] = str(approved)
    repository.save(job)
    return settings, repository, job


class _TranslationHandler(BaseHTTPRequestHandler):
    attempts = 0
    request_payload = None

    def do_POST(self):
        type(self).attempts += 1
        length = int(self.headers["Content-Length"])
        type(self).request_payload = json.loads(self.rfile.read(length))
        if type(self).attempts == 1:
            self.send_response(500)
            self.end_headers()
            return
        content = json.dumps(
            {
                "translations": [
                    {"id": "seg-0001", "text": "今天"},
                    {"id": "seg-0002", "text": "这是测试"},
                ]
            },
            ensure_ascii=False,
        )
        response = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format, *_args):
        return


def test_local_translation_retries_and_creates_review_draft(tmp_path: Path) -> None:
    _TranslationHandler.attempts = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TranslationHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings, repository, job = _job(
            tmp_path,
            translation_base_url=f"http://127.0.0.1:{server.server_port}",
            translation_model="local-test-model",
            translation_timeout_seconds=2,
            translation_max_attempts=2,
            translation_disable_thinking=True,
        )
        translated = translate(
            job, repository, Orchestrator(repository), settings, backend="local-openai"
        )
    finally:
        server.shutdown()
        server.server_close()

    assert _TranslationHandler.attempts == 2
    assert _TranslationHandler.request_payload["model"] == "local-test-model"
    assert _TranslationHandler.request_payload["messages"][1]["content"].endswith(
        "/no_think"
    )
    assert translated.status == JobStatus.TRANSLATION_REVIEW
    segments = load_segments(Path(translated.artifacts["translation_draft"]))
    assert [segment.zh_text_draft for segment in segments] == ["今天", "这是测试"]
    assert [segment.speaker for segment in segments] == ["spk-a", "spk-b"]
    review = export_review(translated, repository, "translation", tmp_path / "review.tsv")
    assert "今天" in review.read_text(encoding="utf-8-sig")


def test_manual_translation_creates_empty_review_draft(tmp_path: Path) -> None:
    settings, repository, job = _job(tmp_path)
    translated = translate(job, repository, Orchestrator(repository), settings)
    segments = load_segments(Path(translated.artifacts["translation_draft"]))
    assert all(segment.zh_text_draft is None for segment in segments)
    assert translated.stages["translate"].metrics["human_approval_required"] is True
    assert translated.stages["translate"].metrics["thinking_disabled"] is False


class _RefinementHandler(BaseHTTPRequestHandler):
    requests: ClassVar[list[dict]] = []

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        payload = json.loads(self.rfile.read(length))
        type(self).requests.append(payload)
        refined = len(type(self).requests) == 2
        texts = ["今天天气很好。", "下一班列车三点半到达。"] if refined else [
            "今日的天气是很好的。",
            "下一辆列车将在三点半的时间到达。",
        ]
        content = json.dumps(
            {
                "translations": [
                    {"id": "seg-0001", "text": texts[0]},
                    {"id": "seg-0002", "text": texts[1]},
                ]
            },
            ensure_ascii=False,
        )
        response = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format, *_args):
        return


def test_local_translation_preserves_initial_and_refines_draft(tmp_path: Path) -> None:
    _RefinementHandler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RefinementHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings, repository, job = _job(
            tmp_path,
            translation_base_url=f"http://127.0.0.1:{server.server_port}",
            translation_model="local-test-model",
            translation_refine=True,
            translation_chars_per_second=4,
        )
        translated = translate(
            job, repository, Orchestrator(repository), settings, backend="local-openai"
        )
    finally:
        server.shutdown()
        server.server_close()

    assert len(_RefinementHandler.requests) == 2
    initial_items = json.loads(
        _RefinementHandler.requests[0]["messages"][1]["content"]
    )["items"]
    assert [item["max_zh_chars"] for item in initial_items] == [6, 6]
    initial = load_segments(Path(translated.artifacts["translation_initial"]))
    draft = load_segments(Path(translated.artifacts["translation_draft"]))
    assert initial[0].zh_text_draft == "今日的天气是很好的。"
    assert draft[0].zh_text_draft == "今天天气很好。"
    assert translated.stages["translate"].metrics["refined_count"] == 2
    assert translated.stages["translate"].metrics["refined_changed_count"] == 2


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:8000",
        "ftp://127.0.0.1:8000",
        "http://user:password@127.0.0.1:8000",
        "http://127.0.0.1",
    ],
)
def test_translation_endpoint_rejects_unsafe_url(url: str) -> None:
    with pytest.raises(ValueError):
        normalize_local_base_url(url)
