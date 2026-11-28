import pytest

from linguadub.align import resolve_alignment_timing


def test_alignment_timing_keeps_safe_tempo_without_padding() -> None:
    timing = resolve_alignment_timing(3.12, 3.68)

    assert timing.raw_tempo == pytest.approx(0.847826)
    assert timing.applied_tempo == timing.raw_tempo
    assert timing.padding_seconds == 0


def test_alignment_timing_clamps_and_pads_small_gap() -> None:
    timing = resolve_alignment_timing(2.64, 3.62)

    assert timing.raw_tempo == pytest.approx(0.729282)
    assert timing.applied_tempo == 0.75
    assert timing.padding_seconds == pytest.approx(0.1)


def test_alignment_timing_accepts_gap_below_both_limits() -> None:
    timing = resolve_alignment_timing(6.24, 9.0)

    assert timing.applied_tempo == 0.75
    assert timing.padding_seconds == pytest.approx(0.68)
    assert timing.padding_seconds / 9.0 < 0.10


@pytest.mark.parametrize(
    ("generated", "target"),
    [
        (3.0, 6.0),
        (0.6, 1.0),
    ],
)
def test_alignment_timing_rejects_excessive_padding(
    generated: float, target: float
) -> None:
    with pytest.raises(RuntimeError, match="requires .* padding"):
        resolve_alignment_timing(generated, target)


def test_alignment_timing_rejects_audio_over_safe_maximum() -> None:
    with pytest.raises(RuntimeError, match="exceeds safe maximum"):
        resolve_alignment_timing(5.24, 4.0)


@pytest.mark.parametrize(("generated", "target"), [(0, 1), (1, 0), (-1, 1)])
def test_alignment_timing_requires_positive_durations(
    generated: float, target: float
) -> None:
    with pytest.raises(ValueError, match="greater than zero"):
        resolve_alignment_timing(generated, target)
