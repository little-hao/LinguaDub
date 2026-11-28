from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from linguadub.domain.job import utc_now


class VoiceReference(BaseModel):
    speaker: str
    audio_path: str
    ref_text: str
    source_start_ms: int = Field(ge=0)
    source_end_ms: int = Field(gt=0)
    authorization: str
    created_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def validate_reference(self) -> "VoiceReference":
        duration = self.source_end_ms - self.source_start_ms
        if duration < 3000 or duration > 8000:
            raise ValueError("voice reference must be between 3 and 8 seconds")
        if not self.ref_text.strip():
            raise ValueError("ref_text must be an exact non-empty transcript")
        if self.authorization not in {"self", "explicit", "licensed", "synthetic"}:
            raise ValueError("authorization must be self, explicit, licensed, or synthetic")
        return self

