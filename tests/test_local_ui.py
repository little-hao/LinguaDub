import csv
import io
import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from linguadub.domain.job import Job, SourceFile
from linguadub.domain.segment import Segment
from linguadub.files import write_jsonl
from linguadub.local_ui import create_ui_server, validate_ui_host
from linguadub.repository import JobRepository
from linguadub.review import load_segments
from linguadub.settings import Settings


def _server(tmp_path: Path):
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "jobs.sqlite3",
        minimum_free_bytes=1,
    )
    repository = JobRepository(settings)
    repository.create_layout("job-ui")
    job = Job(
        id="job-ui",
        title="本地界面测试",
        source_language="en",
        source=SourceFile(path="/tmp/input.mp4", sha256="a" * 64, size_bytes=1),
    )
    repository.save(job)
    server = create_ui_server(settings, port=0, token="test-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, repository


def _url(server, path: str) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}{path}"


def _json_request(server, path: str, *, method: str = "GET", payload=None, token=True):
    headers = {"X-LinguaDub-Token": "test-token"} if token else {}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = Request(_url(server, path), data=data, headers=headers, method=method)
    with urlopen(request, timeout=5) as response:
        return response.status, dict(response.headers), json.loads(response.read())


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "example.com"])
def test_ui_rejects_non_loopback_host(host: str) -> None:
    with pytest.raises(ValueError, match="loopback"):
        validate_ui_host(host)


def test_ui_requires_token_and_lists_jobs(tmp_path: Path) -> None:
    server, thread, _repository = _server(tmp_path)
    try:
        with pytest.raises(HTTPError) as denied:
            _json_request(server, "/api/jobs", token=False)
        assert denied.value.code == 403

        status, headers, payload = _json_request(server, "/api/jobs")
        assert status == 200
        assert headers["Cache-Control"] == "no-store"
        assert payload["jobs"][0]["id"] == "job-ui"

        with urlopen(_url(server, "/?token=test-token"), timeout=5) as response:
            html = response.read().decode()
        assert "LinguaDub 本地任务" in html
        assert "test-token" in html
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ui_cancel_requires_post_token(tmp_path: Path) -> None:
    server, thread, repository = _server(tmp_path)
    try:
        with pytest.raises(HTTPError) as denied:
            _json_request(
                server,
                "/api/jobs/job-ui/cancel",
                method="POST",
                payload={},
                token=False,
            )
        assert denied.value.code == 403

        status, _headers, payload = _json_request(
            server, "/api/jobs/job-ui/cancel", method="POST", payload={}
        )
        assert status == 200
        assert payload["status"] == "cancelled"
        assert repository.load("job-ui").status.value == "cancelled"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ui_exports_and_imports_transcript_review(tmp_path: Path) -> None:
    server, thread, repository = _server(tmp_path)
    job = repository.load("job-ui")
    raw = repository.job_dir(job.id) / "transcript/segments.jsonl"
    write_jsonl(
        raw,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=1000,
                source_lang="en",
                source_text_raw="Helo",
            )
        ],
    )
    job.artifacts["transcript_segments"] = str(raw)
    repository.save(job)
    try:
        request = Request(
            _url(server, "/api/jobs/job-ui/review/transcript"),
            headers={"X-LinguaDub-Token": "test-token"},
        )
        with urlopen(request, timeout=5) as response:
            exported = response.read().decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(exported), delimiter="\t"))
        rows[0]["source_text"] = "Hello"
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)

        status, _headers, payload = _json_request(
            server,
            "/api/jobs/job-ui/review",
            method="POST",
            payload={"stage": "transcript", "content": buffer.getvalue()},
        )

        assert status == 200
        assert payload["status"] == "imported"
        approved = Path(repository.load("job-ui").artifacts["transcript_approved"])
        assert load_segments(approved)[0].source_text_approved == "Hello"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
