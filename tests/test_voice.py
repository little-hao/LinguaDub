import pytest
from pydantic import ValidationError

from linguadub.domain.voice import VoiceReference


def test_voice_reference_requires_authorization_and_safe_duration() -> None:
    reference = VoiceReference(
        speaker="spk-01",
        audio_path="voice.wav",
        ref_text="Synthetic reference",
        source_start_ms=1000,
        source_end_ms=6000,
        authorization="synthetic",
    )
    assert reference.source_end_ms - reference.source_start_ms == 5000

    with pytest.raises(ValidationError):
        VoiceReference(
            speaker="spk-01",
            audio_path="voice.wav",
            ref_text="Too short",
            source_start_ms=0,
            source_end_ms=1000,
            authorization="synthetic",
        )

