import json
from pathlib import Path

from linguadub.domain.segment import Segment
from linguadub.stages.transcribe import (
    _checkpoint_signature,
    _chunk_ranges,
    _deduplicate_segment_overlaps,
    _load_completed_chunks,
    _segments_from_whisper,
    _silence_aligned_ranges,
    _silence_midpoints,
)


def test_normalizes_whisper_json(tmp_path: Path) -> None:
    source = tmp_path / "whisper.json"
    source.write_text(
        json.dumps(
            {
                "transcription": [
                    {
                        "offsets": {"from": 0, "to": 3600},
                        "text": " Hello world. ",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    segments = _segments_from_whisper(source, "en")
    assert segments[0].id == "seg-0001"
    assert segments[0].source_text_raw == "Hello world."
    assert segments[0].end_ms == 3600


def test_offsets_and_ids_are_global_across_chunks(tmp_path: Path) -> None:
    source = tmp_path / "chunk.json"
    source.write_text(
        json.dumps(
            {"transcription": [{"offsets": {"from": 100, "to": 900}, "text": "Hi"}]}
        ),
        encoding="utf-8",
    )
    segments = _segments_from_whisper(source, "en", offset_ms=10_000, starting_index=4)
    assert segments[0].id == "seg-0004"
    assert segments[0].start_ms == 10_100
    assert segments[0].end_ms == 10_900


def test_chunk_ranges_cover_duration_without_overlap() -> None:
    assert _chunk_ranges(25_001, 10_000) == [
        (0, 10_000),
        (10_000, 20_000),
        (20_000, 25_001),
    ]


def test_silence_aligned_ranges_prefer_sentence_gaps() -> None:
    output = """
    silence_start: 8.500
    silence_end: 9.100 | silence_duration: 0.600
    silence_start: 20.100
    silence_end: 20.700 | silence_duration: 0.600
    silence_start: 29.600
    silence_end: 30.100 | silence_duration: 0.500
    """
    points = _silence_midpoints(output)
    assert points == [8_800, 20_400, 29_850]
    assert _silence_aligned_ranges(43_840, 5_000, points) == [
        (0, 8_800),
        (8_800, 20_400),
        (20_400, 29_850),
        (29_850, 43_840),
    ]


def test_empty_whisper_chunk_is_allowed_when_requested(tmp_path: Path) -> None:
    source = tmp_path / "silence.json"
    source.write_text('{"transcription": []}', encoding="utf-8")
    assert _segments_from_whisper(source, "en", require_segments=False) == []


def test_deduplicates_shifted_text_at_chunk_boundary() -> None:
    segments = [
        Segment(
            id="seg-0001",
            start_ms=7_400,
            end_ms=14_600,
            source_lang="en",
            source_text_raw="Speech recognition, voice synthesis, subtitle timing,",
        ),
        Segment(
            id="seg-0002",
            start_ms=11_561,
            end_ms=17_961,
            source_lang="en",
            source_text_raw="voice synthesis, subtitle timing, and final packaging.",
        ),
    ]
    merged = _deduplicate_segment_overlaps(segments)
    assert len(merged) == 2
    assert merged[1].start_ms == 14_600
    assert merged[1].source_text_raw == "and final packaging."


def test_deduplicates_japanese_without_spaces() -> None:
    segments = [
        Segment(
            id="seg-0001",
            start_ms=0,
            end_ms=6000,
            source_lang="ja",
            source_text_raw="音声認識と中国語翻訳を確認します。",
        ),
        Segment(
            id="seg-0002",
            start_ms=4500,
            end_ms=9000,
            source_lang="ja",
            source_text_raw="中国語翻訳を確認します。次に字幕を検査します。",
        ),
    ]
    merged = _deduplicate_segment_overlaps(segments)
    assert merged[1].start_ms == 6000
    assert merged[1].source_text_raw == "次に字幕を検査します。"


def test_deduplicates_japanese_number_variants() -> None:
    segments = [
        Segment(
            id="seg-0001",
            start_ms=19_000,
            end_ms=21_000,
            source_lang="ja",
            source_text_raw="大切な原則は1つです。",
        ),
        Segment(
            id="seg-0002",
            start_ms=20_000,
            end_ms=23_000,
            source_lang="ja",
            source_text_raw="大切な原則は一つです。",
        ),
    ]
    merged = _deduplicate_segment_overlaps(segments)
    assert len(merged) == 1


def test_checkpoint_requires_matching_inputs(tmp_path: Path) -> None:
    audio = tmp_path / "audio.wav"
    model = tmp_path / "model.bin"
    audio.write_bytes(b"audio")
    model.write_bytes(b"model")
    signature = _checkpoint_signature(
        audio,
        model,
        language="ja",
        duration_ms=20_000,
        maximum_chunk_ms=5_000,
        overlap_ms=2_499,
        ranges=[(0, 5_000), (5_000, 20_000)],
    )
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text(
        json.dumps({"signature": signature, "completed_chunks": [0, 1]}),
        encoding="utf-8",
    )
    assert _load_completed_chunks(checkpoint, signature, enabled=True) == {0, 1}
    changed = {**signature, "language": "en"}
    assert _load_completed_chunks(checkpoint, changed, enabled=True) == set()
    assert _load_completed_chunks(checkpoint, signature, enabled=False) == set()

