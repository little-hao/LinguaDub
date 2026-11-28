from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class Segment(BaseModel):
    id: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    speaker: str = "spk-01"
    source_lang: str
    source_text_raw: str
    source_text_approved: str | None = None
    zh_text_draft: str | None = None
    zh_text_approved: str | None = None
    tts_backend: str | None = None
    tts_attempt: int = 0
    tts_qwen_attempts: int = 0
    tts_fallback_reason: str | None = None
    generated_ms: int | None = None
    tempo: float | None = None
    cer: float | None = Field(default=None, ge=0)
    status: str = "transcribed"

    @model_validator(mode="after")
    def validate_times(self) -> Segment:
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be greater than start_ms")
        return self

