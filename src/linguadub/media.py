from __future__ import annotations

import json
from pathlib import Path

from linguadub.process import run_process


def duration_seconds(ffprobe: str, path: Path, *, cancel_path: Path | None = None) -> float:
    result = run_process(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        cancel_path=cancel_path,
    )
    return float(json.loads(result.stdout)["format"]["duration"])


def srt_timestamp(milliseconds: int) -> str:
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"

