from __future__ import annotations

import json
import re
from pathlib import Path

from opencc import OpenCC

from linguadub.process import run_process
from linguadub.settings import Settings

_TRADITIONAL_TO_SIMPLIFIED = OpenCC("t2s")


def normalize_chinese(text: str) -> str:
    simplified = _TRADITIONAL_TO_SIMPLIFIED.convert(text)
    return "".join(
        re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff0-9A-Za-z]", simplified)
    ).lower()


def character_error_rate(reference: str, hypothesis: str) -> float:
    expected = normalize_chinese(reference)
    actual = normalize_chinese(hypothesis)
    if not expected:
        return 0.0 if not actual else 1.0
    previous = list(range(len(actual) + 1))
    for row, expected_char in enumerate(expected, start=1):
        current = [row]
        for column, actual_char in enumerate(actual, start=1):
            insert = current[column - 1] + 1
            delete = previous[column] + 1
            replace = previous[column - 1] + (expected_char != actual_char)
            current.append(min(insert, delete, replace))
        previous = current
    return previous[-1] / len(expected)


def backtranscribe_chinese(
    audio: Path,
    prefix: Path,
    settings: Settings,
    log_path: Path,
    *,
    cancel_path: Path | None = None,
) -> tuple[str, Path]:
    if not settings.whisper or not settings.whisper_model:
        raise RuntimeError("Whisper and model are required for TTS quality gate")
    command = [
        settings.whisper,
        "-m",
        str(Path(settings.whisper_model).expanduser().resolve()),
        "-f",
        str(audio),
        "-l",
        "zh",
        "-oj",
        "-of",
        str(prefix),
        "-t",
        "4",
    ]
    run_process(command, log_path=log_path, cancel_path=cancel_path)
    output = prefix.with_suffix(".json")
    data = json.loads(output.read_text(encoding="utf-8"))
    text = "".join(item.get("text", "") for item in data.get("transcription", [])).strip()
    if not text:
        raise RuntimeError("Chinese back-transcription returned no text")
    return text, output

