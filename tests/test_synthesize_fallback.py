from pathlib import Path

import pytest

from linguadub.domain.job import Job, SourceFile
from linguadub.domain.segment import Segment
from linguadub.domain.voice import VoiceReference
from linguadub.files import atomic_write_json, write_jsonl
from linguadub.orchestrator import Orchestrator
from linguadub.qwen_batch_worker import generation_options, normalize_language
from linguadub.repository import JobRepository
from linguadub.review import load_segments
from linguadub.settings import Settings
from linguadub.synthesize import (
    CONSERVATIVE_GENERATION,
    _chunks,
    _qwen_generation_options,
    _speaker_batches,
    synthesize,
)


def test_qwen_batches_are_limited_to_three() -> None:
    segments = [
        Segment(
            id=f"seg-{index:04d}",
            start_ms=index * 1000,
            end_ms=(index + 1) * 1000,
            source_lang="en",
            source_text_raw="test",
        )
        for index in range(7)
    ]
    batches = _chunks(segments)
    assert [len(batch) for batch in batches] == [3, 3, 1]


def test_qwen_batches_are_grouped_by_speaker_in_first_seen_order() -> None:
    segments = [
        Segment(
            id=f"seg-{index:04d}",
            start_ms=index * 1000,
            end_ms=(index + 1) * 1000,
            speaker=speaker,
            source_lang="ja",
            source_text_raw="テスト",
        )
        for index, speaker in enumerate(
            ("spk-b", "spk-a", "spk-b", "spk-b", "spk-b", "spk-a")
        )
    ]

    batches = _speaker_batches(segments)

    assert [speaker for speaker, _ in batches] == ["spk-b", "spk-b", "spk-a"]
    assert [[segment.id for segment in batch] for _, batch in batches] == [
        ["seg-0000", "seg-0002", "seg-0003"],
        ["seg-0004"],
        ["seg-0001", "seg-0005"],
    ]
    overridden = _speaker_batches(segments, "spk-override")
    assert [speaker for speaker, _ in overridden] == ["spk-override", "spk-override"]


def test_qwen_generation_policy_uses_measured_language_defaults() -> None:
    assert _qwen_generation_options("en", 1) == CONSERVATIVE_GENERATION
    assert _qwen_generation_options("en", 2) == CONSERVATIVE_GENERATION
    assert _qwen_generation_options("ja", 1) == {}
    assert _qwen_generation_options("ja", 2) == CONSERVATIVE_GENERATION
    assert _qwen_generation_options("fr", 1) == {}


def test_qwen_language_aliases_use_model_supported_names() -> None:
    assert normalize_language(None) == "chinese"
    assert normalize_language("zh") == "chinese"
    assert normalize_language("zh-CN") == "chinese"
    assert normalize_language("ja") == "japanese"


def test_qwen_generation_options_are_allowlisted_and_validated() -> None:
    assert generation_options(
        {"temperature": 0.5, "top_p": 0.8, "top_k": 20}
    ) == {"temperature": 0.5, "top_p": 0.8, "top_k": 20}
    with pytest.raises(ValueError, match="unsupported generation options"):
        generation_options({"unsafe": 1})
    with pytest.raises(ValueError, match="top_p"):
        generation_options({"top_p": 0})


def test_qwen_high_cer_falls_back_to_system(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "db",
    )
    repository = JobRepository(settings)
    repository.create_layout("job-1")
    job = Job(
        id="job-1",
        title="Fallback",
        source_language="ja",
        source=SourceFile(path="/tmp/a.mp4", sha256="a" * 64, size_bytes=1),
    )
    translation = repository.job_dir(job.id) / "translation" / "translation.approved.jsonl"
    write_jsonl(
        translation,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=3000,
                source_lang="ja",
                source_text_raw="テスト",
                source_text_approved="テスト",
                zh_text_approved="中文测试",
            )
        ],
    )
    voice_audio = repository.job_dir(job.id) / "voice" / "spk-01.wav"
    voice_audio.write_bytes(b"voice")
    voice_manifest = repository.job_dir(job.id) / "voice" / "spk-01.json"
    atomic_write_json(
        voice_manifest,
        VoiceReference(
            speaker="spk-01",
            audio_path=str(voice_audio),
            ref_text="テスト音声です",
            source_start_ms=0,
            source_end_ms=3000,
            authorization="synthetic",
        ),
    )
    job.artifacts["translation_approved"] = str(translation)
    job.artifacts["voice_reference_spk-01"] = str(voice_manifest)
    repository.save(job)

    clone_modes = []
    generations = []

    def fake_qwen(
        segments,
        output_dir,
        settings,
        log_path,
        reference,
        attempt,
        cancel_path=None,
        clone_mode="icl",
        generation=None,
    ):
        clone_modes.append(clone_mode)
        generations.append(generation)
        outputs = {}
        for segment in segments:
            output = output_dir / f"{segment.id}_attempt{attempt}.wav"
            output.write_bytes(b"qwen")
            segment.tts_attempt = attempt
            segment.tts_backend = "qwen3_base_8bit"
            outputs[segment.id] = output
        return outputs, 123456

    def fake_system(segment, output, settings, log_path, voice, rate, cancel_path=None):
        output.write_bytes(b"system")
        segment.tts_backend = "macos_say:Tingting:160wpm"
        segment.tts_attempt = 1

    monkeypatch.setattr("linguadub.synthesize.ensure_memory_headroom", lambda: 50)
    monkeypatch.setattr("linguadub.synthesize._qwen_batch_tts", fake_qwen)
    monkeypatch.setattr("linguadub.synthesize._quality_gate", lambda *args: 0.8)
    monkeypatch.setattr("linguadub.synthesize._system_tts", fake_system)

    result = synthesize(
        job,
        repository,
        Orchestrator(repository),
        settings,
        backend="qwen",
    )
    segment = load_segments(Path(result.artifacts["voiced_segments"]))[0]
    assert segment.tts_backend.startswith("macos_say")
    assert segment.tts_fallback_reason == "qwen_cer:0.8000"
    assert segment.tts_attempt == 2
    assert clone_modes == ["speaker_embedding"]
    assert generations == [{}]


def test_japanese_clone_uses_speaker_embedding_and_cer_gate(
    tmp_path: Path, monkeypatch
) -> None:
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "db",
    )
    repository = JobRepository(settings)
    repository.create_layout("job-ja-default")
    job = Job(
        id="job-ja-default",
        title="Japanese speaker embedding",
        source_language="ja",
        source=SourceFile(path="/tmp/a.mp4", sha256="a" * 64, size_bytes=1),
    )
    translation = repository.job_dir(job.id) / "translation" / "translation.approved.jsonl"
    write_jsonl(
        translation,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=3000,
                source_lang="ja",
                source_text_raw="テスト",
                source_text_approved="テスト",
                zh_text_approved="中文测试",
            )
        ],
    )
    voice_audio = repository.job_dir(job.id) / "voice" / "spk-01.wav"
    voice_audio.write_bytes(b"voice")
    voice_manifest = repository.job_dir(job.id) / "voice" / "spk-01.json"
    atomic_write_json(
        voice_manifest,
        VoiceReference(
            speaker="spk-01",
            audio_path=str(voice_audio),
            ref_text="テスト音声です",
            source_start_ms=0,
            source_end_ms=3000,
            authorization="synthetic",
        ),
    )
    job.artifacts["translation_approved"] = str(translation)
    job.artifacts["voice_reference_spk-01"] = str(voice_manifest)
    repository.save(job)

    clone_modes = []
    generations = []

    def fake_qwen(
        segments,
        output_dir,
        settings,
        log_path,
        reference,
        attempt,
        cancel_path=None,
        clone_mode="icl",
        generation=None,
    ):
        clone_modes.append(clone_mode)
        generations.append(generation)
        outputs = {}
        for segment in segments:
            output = output_dir / f"{segment.id}_attempt{attempt}.wav"
            output.write_bytes(b"qwen")
            segment.tts_attempt = attempt
            segment.tts_backend = "qwen3_base_8bit"
            outputs[segment.id] = output
        return outputs, 123456

    def fail_system(*args, **kwargs):
        raise AssertionError("Passing Japanese Qwen audio must not use system TTS")

    monkeypatch.setattr("linguadub.synthesize.ensure_memory_headroom", lambda: 50)
    monkeypatch.setattr("linguadub.synthesize._qwen_batch_tts", fake_qwen)
    quality_results = iter((0.2, 0.1))
    monkeypatch.setattr(
        "linguadub.synthesize._quality_gate", lambda *args: next(quality_results)
    )
    monkeypatch.setattr("linguadub.synthesize._system_tts", fail_system)

    result = synthesize(
        job,
        repository,
        Orchestrator(repository),
        settings,
        backend="qwen",
    )
    segment = load_segments(Path(result.artifacts["voiced_segments"]))[0]
    assert segment.tts_backend == "qwen3_base_8bit"
    assert segment.status == "voiced_qwen_qc_passed"
    assert segment.cer == 0.1
    assert clone_modes == ["speaker_embedding", "speaker_embedding"]
    assert generations == [{}, CONSERVATIVE_GENERATION]


def test_japanese_cer_boundaries_retry_select_and_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "db",
    )
    repository = JobRepository(settings)
    repository.create_layout("job-ja-boundaries")
    job = Job(
        id="job-ja-boundaries",
        title="Japanese CER boundaries",
        source_language="ja",
        source=SourceFile(path="/tmp/a.mp4", sha256="a" * 64, size_bytes=1),
    )
    translation = repository.job_dir(job.id) / "translation" / "translation.approved.jsonl"
    segments = [
        Segment(
            id=f"seg-{index:04d}",
            start_ms=(index - 1) * 3000,
            end_ms=index * 3000,
            source_lang="ja",
            source_text_raw="テスト",
            source_text_approved="テスト",
            zh_text_approved=f"中文测试{index}",
        )
        for index in range(1, 4)
    ]
    write_jsonl(translation, segments)
    voice_audio = repository.job_dir(job.id) / "voice" / "spk-01.wav"
    voice_audio.write_bytes(b"voice")
    voice_manifest = repository.job_dir(job.id) / "voice" / "spk-01.json"
    atomic_write_json(
        voice_manifest,
        VoiceReference(
            speaker="spk-01",
            audio_path=str(voice_audio),
            ref_text="テスト音声です",
            source_start_ms=0,
            source_end_ms=3000,
            authorization="synthetic",
        ),
    )
    job.artifacts["translation_approved"] = str(translation)
    job.artifacts["voice_reference_spk-01"] = str(voice_manifest)
    repository.save(job)

    calls: list[tuple[int, list[str], dict[str, float | int] | None]] = []

    def fake_qwen(
        segments,
        output_dir,
        settings,
        log_path,
        reference,
        attempt,
        cancel_path=None,
        clone_mode="icl",
        generation=None,
    ):
        calls.append((attempt, [segment.id for segment in segments], generation))
        outputs = {}
        for segment in segments:
            output = output_dir / f"{segment.id}_attempt{attempt}.wav"
            output.write_bytes(f"attempt-{attempt}".encode())
            segment.tts_attempt = attempt
            segment.tts_backend = "qwen3_base_8bit"
            outputs[segment.id] = output
        return outputs, 123456

    quality_results = iter((0.15, 0.30, 0.3001, 0.30))

    def fake_system(segment, output, settings, log_path, voice, rate, cancel_path=None):
        output.write_bytes(b"system")
        segment.tts_backend = "macos_say:Tingting:160wpm"
        segment.tts_attempt = 1

    monkeypatch.setattr("linguadub.synthesize.ensure_memory_headroom", lambda: 50)
    monkeypatch.setattr("linguadub.synthesize._qwen_batch_tts", fake_qwen)
    monkeypatch.setattr(
        "linguadub.synthesize._quality_gate",
        lambda *args: next(quality_results),
    )
    monkeypatch.setattr("linguadub.synthesize._system_tts", fake_system)

    result = synthesize(
        job,
        repository,
        Orchestrator(repository),
        settings,
        backend="qwen",
    )
    voiced = load_segments(Path(result.artifacts["voiced_segments"]))

    assert calls == [
        (1, ["seg-0001", "seg-0002", "seg-0003"], {}),
        (2, ["seg-0002"], CONSERVATIVE_GENERATION),
    ]
    assert voiced[0].status == "voiced_qwen_qc_passed"
    assert voiced[0].cer == 0.15
    assert voiced[0].tts_attempt == 1
    assert voiced[1].status == "voiced_qwen_qc_passed"
    assert voiced[1].cer == 0.30
    assert voiced[1].tts_attempt == 1
    assert (repository.job_dir(job.id) / "voice/segments/seg-0002.wav").read_bytes() == b"attempt-1"
    assert voiced[2].status == "fallback_system"
    assert voiced[2].tts_fallback_reason == "qwen_cer:0.3001"
    assert voiced[2].tts_attempt == 2


def test_qwen_routes_each_speaker_and_only_falls_back_missing_reference(
    tmp_path: Path, monkeypatch
) -> None:
    settings = Settings(
        project_root=tmp_path,
        jobs_root=tmp_path / "jobs",
        database_path=tmp_path / "db",
    )
    repository = JobRepository(settings)
    repository.create_layout("job-multi-speaker")
    job = Job(
        id="job-multi-speaker",
        title="Multi-speaker routing",
        source_language="ja",
        source=SourceFile(path="/tmp/a.mp4", sha256="a" * 64, size_bytes=1),
    )
    translation = repository.job_dir(job.id) / "translation" / "translation.approved.jsonl"
    write_jsonl(
        translation,
        [
            Segment(
                id="seg-0001",
                start_ms=0,
                end_ms=3000,
                speaker="spk-a",
                source_lang="ja",
                source_text_raw="一",
                zh_text_approved="第一句",
            ),
            Segment(
                id="seg-0002",
                start_ms=3000,
                end_ms=6000,
                speaker="spk-b",
                source_lang="ja",
                source_text_raw="二",
                zh_text_approved="第二句",
            ),
            Segment(
                id="seg-0003",
                start_ms=6000,
                end_ms=9000,
                speaker="spk-a",
                source_lang="ja",
                source_text_raw="三",
                zh_text_approved="第三句",
            ),
        ],
    )
    voice_audio = repository.job_dir(job.id) / "voice" / "spk-a.wav"
    voice_audio.write_bytes(b"voice-a")
    voice_manifest = repository.job_dir(job.id) / "voice" / "spk-a.json"
    atomic_write_json(
        voice_manifest,
        VoiceReference(
            speaker="spk-a",
            audio_path=str(voice_audio),
            ref_text="テスト音声です",
            source_start_ms=0,
            source_end_ms=3000,
            authorization="synthetic",
        ),
    )
    job.artifacts["translation_approved"] = str(translation)
    job.artifacts["voice_reference_spk-a"] = str(voice_manifest)
    repository.save(job)

    routed: list[tuple[str, list[str]]] = []

    def fake_qwen(
        segments,
        output_dir,
        settings,
        log_path,
        reference,
        attempt,
        cancel_path=None,
        clone_mode="icl",
        generation=None,
    ):
        routed.append((reference.speaker, [segment.id for segment in segments]))
        outputs = {}
        for segment in segments:
            output = output_dir / f"{segment.id}_attempt{attempt}.wav"
            output.write_bytes(b"qwen-a")
            segment.tts_backend = "qwen3_base_8bit"
            segment.tts_attempt = attempt
            segment.tts_qwen_attempts = attempt
            outputs[segment.id] = output
        return outputs, 123456

    def fake_system(segment, output, settings, log_path, voice, rate, cancel_path=None):
        output.write_bytes(b"system-b")
        segment.tts_backend = "macos_say:Tingting:160wpm"
        segment.tts_attempt = 1

    monkeypatch.setattr("linguadub.synthesize.ensure_memory_headroom", lambda: 50)
    monkeypatch.setattr("linguadub.synthesize._qwen_batch_tts", fake_qwen)
    monkeypatch.setattr("linguadub.synthesize._quality_gate", lambda *args: 0.0)
    monkeypatch.setattr("linguadub.synthesize._system_tts", fake_system)

    result = synthesize(
        job,
        repository,
        Orchestrator(repository),
        settings,
        backend="qwen",
    )
    voiced = load_segments(Path(result.artifacts["voiced_segments"]))

    assert routed == [("spk-a", ["seg-0001", "seg-0003"])]
    assert [segment.status for segment in voiced] == [
        "voiced_qwen_qc_passed",
        "fallback_system_missing_voice_reference",
        "voiced_qwen_qc_passed",
    ]
    assert voiced[1].tts_fallback_reason == "missing_voice_reference:spk-b"
    assert voiced[1].tts_qwen_attempts == 0

