from pydantic import BaseModel, Field


class QCReport(BaseModel):
    passed: bool = False
    duration_delta_ms: int | None = None
    integrated_lufs: float | None = None
    true_peak_dbfs: float | None = None
    subtitle_frames: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    failures: list[str] = Field(default_factory=list)

