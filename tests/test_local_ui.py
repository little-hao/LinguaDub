import csv
import io
import json
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from linguadub.domain.job import Job, JobStatus, SourceFile
from linguadub.domain.segment import Segment
from linguadub.domain.voice import VoiceReference
from linguadub.files import write_jsonl
from linguadub.local_ui import _parse_byte_range, create_ui_server, validate_ui_host
from linguadub.repository import JobRepository
from linguadub.review import load_segments
from linguadub.settings import Settings


def _server(tmp_path: Path, *, ffmpeg: str | None = None):
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "jobs.sqlite3",
        ffmpeg=ffmpeg,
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


def _wait_for_action(server, job_id: str) -> dict:
    for _ in range(100):
        action = server.ui_state.action(job_id)
        if action and action["status"] not in {"queued", "running"}:
            return action
        time.sleep(0.01)
    raise AssertionError("UI action did not finish")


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


def test_ui_clears_cancel_without_resuming_job(tmp_path: Path) -> None:
    server, thread, repository = _server(tmp_path)
    try:
        _status, _headers, cancelled = _json_request(
            server, "/api/jobs/job-ui/cancel", method="POST", payload={}
        )
        assert cancelled["previous_status"] == "created"

        _status, _headers, detail = _json_request(server, "/api/jobs/job-ui")
        assert detail["cancellation"] == {
            "requested": True,
            "previous_status": "created",
            "recoverable": True,
        }
        assert detail["suggested_next_step"]["code"] == "clear_cancel"

        _status, _headers, restored = _json_request(
            server, "/api/jobs/job-ui/uncancel", method="POST", payload={}
        )
        assert restored == {
            "status": "cancellation_cleared",
            "restored_status": "created",
        }
        assert repository.load("job-ui").status.value == "created"
        assert server.ui_state.action("job-ui") is None
        assert not (repository.job_dir("job-ui") / "CANCEL_REQUESTED").exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ui_rejects_invalid_voice_reference_options(tmp_path: Path) -> None:
    server, thread, _repository = _server(tmp_path, ffmpeg="fake-ffmpeg")
    try:
        for payload in (
            {
                "speaker": "../speaker",
                "start_ms": 0,
                "end_ms": 5000,
                "ref_text": "authorized sample",
                "authorization": "self",
            },
            {
                "speaker": "spk-01",
                "start_ms": 0,
                "end_ms": 5000,
                "ref_text": "authorized sample",
                "authorization": "unknown",
            },
            {
                "speaker": "spk-01",
                "start_ms": 0,
                "end_ms": 2000,
                "ref_text": "authorized sample",
                "authorization": "self",
            },
        ):
            with pytest.raises(HTTPError) as denied:
                _json_request(
                    server,
                    "/api/jobs/job-ui/voice-reference",
                    method="POST",
                    payload=payload,
                )
            assert denied.value.code == 400
        assert server.ui_state.action("job-ui") is None
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ui_creates_and_previews_authorized_voice_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, thread, repository = _server(tmp_path, ffmpeg="fake-ffmpeg")
    job = repository.load("job-ui")
    source_audio = repository.job_dir(job.id) / "audio/source_48k.wav"
    source_audio.write_bytes(b"source-audio")
    job.artifacts["audio_source_48k"] = str(source_audio)
    repository.save(job)

    def fake_run_process(command, **_kwargs):
        Path(command[-1]).write_bytes(b"RIFFauthorized-voice")

    monkeypatch.setattr("linguadub.voice_reference.run_process", fake_run_process)
    try:
        status, _headers, queued = _json_request(
            server,
            "/api/jobs/job-ui/voice-reference",
            method="POST",
            payload={
                "speaker": "spk-ja",
                "start_ms": 1000,
                "end_ms": 6000,
                "ref_text": "わたしの授权済みサンプルです。",
                "authorization": "explicit",
            },
        )
        assert status == 202
        assert queued["status"] == "queued"
        assert _wait_for_action(server, "job-ui")["status"] == "completed"

        _status, _headers, detail = _json_request(server, "/api/jobs/job-ui")
        reference = detail["voice_references"][0]
        assert reference == {
            "speaker": "spk-ja",
            "valid": True,
            "authorization": "explicit",
            "ref_text": "わたしの授权済みサンプルです。",
            "start_ms": 1000,
            "end_ms": 6000,
            "duration_ms": 5000,
            "audio_key": "voice_reference_audio_spk-ja",
        }
        assert str(tmp_path) not in json.dumps(reference, ensure_ascii=False)
        saved = repository.load("job-ui")
        assert "voice_reference_spk-ja" in saved.artifacts
        assert "voice_reference_audio_spk-ja" in saved.artifacts

        with urlopen(
            _url(
                server,
                "/api/jobs/job-ui/media/voice_reference_audio_spk-ja?token=test-token",
            ),
            timeout=5,
        ) as response:
            assert response.read() == b"RIFFauthorized-voice"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ui_suggests_missing_speaker_voice_reference(tmp_path: Path) -> None:
    server, thread, repository = _server(tmp_path)
    job = repository.load("job-ui")
    approved = repository.job_dir(job.id) / "translation/translation.approved.jsonl"
    write_jsonl(
        approved,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=1000,
                source_lang="en",
                source_text_raw="One",
                speaker="spk-a",
                zh_text_approved="一",
            ),
            Segment(
                id="seg-0002",
                start_ms=1000,
                end_ms=2000,
                source_lang="en",
                source_text_raw="Two",
                speaker="spk-b",
                zh_text_approved="二",
            ),
        ],
    )
    voice_audio = repository.job_dir(job.id) / "voice/spk-a.wav"
    voice_audio.write_bytes(b"voice-a")
    voice_manifest = repository.job_dir(job.id) / "voice/spk-a.json"
    voice_manifest.write_text(
        VoiceReference(
            speaker="spk-a",
            audio_path=str(voice_audio),
            ref_text="authorized sample",
            source_start_ms=0,
            source_end_ms=5000,
            authorization="synthetic",
        ).model_dump_json(),
        encoding="utf-8",
    )
    for key in (
        "probe",
        "audio_asr_16k",
        "transcript_segments",
        "transcript_approved",
        "translation_draft",
        "translation_approved",
    ):
        job.artifacts[key] = str(approved)
    job.artifacts["voice_reference_spk-a"] = str(voice_manifest)
    job.artifacts["voice_reference_audio_spk-a"] = str(voice_audio)
    repository.save(job)
    try:
        _status, _headers, detail = _json_request(server, "/api/jobs/job-ui")
        suggestion = detail["suggested_next_step"]
        assert suggestion["code"] == "voice_reference"
        assert suggestion["missing_speakers"] == ["spk-b"]
        assert "spk-b" in suggestion["message"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ui_reports_qwen_result_and_sanitized_system_fallback(tmp_path: Path) -> None:
    server, thread, repository = _server(tmp_path)
    job = repository.load("job-ui")
    voiced = repository.job_dir(job.id) / "voice/voiced_segments.jsonl"
    write_jsonl(
        voiced,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=1000,
                source_lang="en",
                source_text_raw="One",
                source_text_approved="One",
                zh_text_approved="一",
                tts_backend="qwen3_base_8bit",
                cer=0.0,
                status="voiced_qwen_qc_passed",
            ),
            Segment(
                id="seg-0002",
                start_ms=1000,
                end_ms=2000,
                source_lang="en",
                source_text_raw="Two",
                source_text_approved="Two",
                zh_text_approved="二",
                tts_backend="macos_say:Tingting:160wpm",
                tts_fallback_reason="qwen_error:/Users/private/model.safetensors missing",
                status="fallback_system_after_error",
            ),
            Segment(
                id="seg-0003",
                start_ms=2000,
                end_ms=3000,
                source_lang="en",
                source_text_raw="Three",
                source_text_approved="Three",
                zh_text_approved="三",
                tts_backend="macos_say:Tingting:160wpm",
                tts_fallback_reason="missing_voice_reference:/Users/private",
                status="fallback_system_missing_voice_reference",
            ),
        ],
    )
    voice_audio = repository.job_dir(job.id) / "voice/spk-01.wav"
    voice_audio.write_bytes(b"voice")
    voice_manifest = repository.job_dir(job.id) / "voice/spk-01.json"
    voice_manifest.write_text(
        VoiceReference(
            speaker="spk-01",
            audio_path=str(voice_audio),
            ref_text="authorized sample",
            source_start_ms=0,
            source_end_ms=5000,
            authorization="synthetic",
        ).model_dump_json(),
        encoding="utf-8",
    )
    for key in (
        "probe",
        "audio_asr_16k",
        "transcript_segments",
        "transcript_approved",
        "translation_draft",
        "translation_approved",
        "aligned_audio",
        "render_hardsub",
        "qc_report",
    ):
        job.artifacts[key] = str(voiced)
    job.artifacts["voiced_segments"] = str(voiced)
    job.artifacts["voice_reference_spk-01"] = str(voice_manifest)
    job.artifacts["voice_reference_audio_spk-01"] = str(voice_audio)
    job.status = JobStatus.QC_PASSED
    repository.save(job)
    try:
        _status, _headers, detail = _json_request(server, "/api/jobs/job-ui")
        assert detail["synthesis_summary"] == {
            "available": True,
            "segment_count": 3,
            "backend_counts": {
                "qwen3_base_8bit": 1,
                "macos_say:Tingting:160wpm": 2,
            },
            "qwen_passed": 1,
            "fallback_count": 2,
            "fallback_reasons": ["missing_voice_reference", "qwen_error"],
            "cer": {"mean": 0.0, "maximum": 0.0},
        }
        assert detail["suggested_next_step"]["code"] == "inspect_tts_fallback"
        assert "/Users/private" not in json.dumps(detail["synthesis_summary"])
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
