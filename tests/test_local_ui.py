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
from linguadub.local_ui import _parse_byte_range, create_ui_server, validate_ui_host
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
    source = tmp_path / "input.mp4"
    source.write_bytes(b"0123456789")
    job = Job(
        id="job-ui",
        title="本地界面测试",
        source_language="en",
        source=SourceFile(path=str(source), sha256="a" * 64, size_bytes=10),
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


@pytest.mark.parametrize(
    ("header", "expected"),
    [("bytes=2-5", (2, 5)), ("bytes=7-", (7, 9)), ("bytes=-3", (7, 9))],
)
def test_parse_media_byte_range(header: str, expected: tuple[int, int]) -> None:
    assert _parse_byte_range(header, 10) == expected


@pytest.mark.parametrize("header", ["items=0-1", "bytes=10-11", "bytes=5-2", "bytes=0-1,3-4"])
def test_parse_media_byte_range_rejects_invalid_value(header: str) -> None:
    with pytest.raises(ValueError, match="invalid byte range"):
        _parse_byte_range(header, 10)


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


def test_ui_creates_job_from_local_path(tmp_path: Path) -> None:
    server, thread, repository = _server(tmp_path)
    video = tmp_path / "new-video.mp4"
    video.write_bytes(b"new-video")
    try:
        status, _headers, payload = _json_request(
            server,
            "/api/jobs",
            method="POST",
            payload={
                "video_path": str(video),
                "language": "ja",
                "title": "新任务",
            },
        )

        assert status == 201
        created = repository.load(payload["job_id"])
        assert created.title == "新任务"
        assert created.source_language == "ja"
        assert created.source.path == str(video.resolve())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ui_serves_registered_media_range_and_rejects_outside_artifact(
    tmp_path: Path,
) -> None:
    server, thread, repository = _server(tmp_path)
    job = repository.load("job-ui")
    media = repository.job_dir(job.id) / "render/output.mp4"
    media.write_bytes(b"abcdefghij")
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"private")
    job.artifacts["render_hardsub"] = str(media)
    job.artifacts["outside"] = str(outside)
    repository.save(job)
    try:
        request = Request(
            _url(
                server,
                "/api/jobs/job-ui/media/render_hardsub?token=test-token",
            ),
            headers={"Range": "bytes=2-5"},
        )
        with urlopen(request, timeout=5) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == "bytes 2-5/10"
            assert response.read() == b"cdef"

        with pytest.raises(HTTPError) as denied:
            urlopen(
                _url(server, "/api/jobs/job-ui/media/outside?token=test-token"),
                timeout=5,
            )
        assert denied.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
