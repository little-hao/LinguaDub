import pytest
from pydantic import ValidationError

from linguadub.domain.segment import Segment


def test_segment_rejects_invalid_time_range() -> None:
    with pytest.raises(ValidationError):
        Segment(
            id="seg-0001",
            start_ms=1000,
            end_ms=1000,
            source_lang="en",
            source_text_raw="hello",
        )


def test_segment_accepts_valid_time_range() -> None:
    segment = Segment(
        id="seg-0001",
        start_ms=0,
        end_ms=1500,
        source_lang="ja",
        source_text_raw="こんにちは",
    )
    assert segment.end_ms - segment.start_ms == 1500

