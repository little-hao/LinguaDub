#!/usr/bin/env python3
"""用 macOS 系统音色为翻译评测规格生成可播放的合成语音。"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

SOURCE_VOICES = {"en": "Samantha", "ja": "Kyoko"}


def _candidate_text(candidate: Any) -> str:
    if isinstance(candidate, str):
        return candidate.strip()
    if isinstance(candidate, dict):
        return str(candidate.get("text", "")).strip()
    return ""


def _synthesize(say: str, voice: str, text: str, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [say, "-v", voice, "-o", str(output), text],
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    if result.returncode != 0 or not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError(f"system voice synthesis failed for {output}: {result.stderr}")


def prepare_spec(
    input_path: Path,
    output_path: Path,
    audio_dir: Path,
    *,
    target_voice: str,
) -> None:
    say = shutil.which("say")
    if not say:
        raise RuntimeError("macOS say command is required")
    data = json.loads(input_path.read_text(encoding="utf-8"))
    prepared = dict(data)
    prepared["material_note"] = (
        "合成英语、日语源语音与同一中文系统音色生成的匿名双候选比较；"
        "只评价翻译听感，不评价真人或音色克隆相似度。"
    )
    prepared_trials: list[dict[str, Any]] = []
    for trial in data.get("trials", []):
        trial_id = str(trial.get("id", ""))
        if not re.fullmatch(r"[A-Za-z0-9._-]+", trial_id):
            raise ValueError(f"unsafe trial ID: {trial_id}")
        language = str(trial.get("source_language", ""))
        if language not in SOURCE_VOICES:
            raise ValueError(f"unsupported source language: {language}")
        source_text = str(trial.get("source_text", "")).strip()
        source_audio = audio_dir / f"{trial_id}-source.aiff"
        _synthesize(say, SOURCE_VOICES[language], source_text, source_audio)
        prepared_trial = dict(trial)
        prepared_trial["source_audio"] = str(source_audio.resolve())
        prepared_candidates: dict[str, dict[str, str]] = {}
        for index, (name, candidate) in enumerate(trial.get("candidates", {}).items(), 1):
            text = _candidate_text(candidate)
            if not text:
                raise ValueError(f"empty candidate text: {trial_id}/{name}")
            audio = audio_dir / f"{trial_id}-candidate-{index}.aiff"
            _synthesize(say, target_voice, text, audio)
            prepared_candidates[str(name)] = {
                "text": text,
                "audio": str(audio.resolve()),
            }
        prepared_trial["candidates"] = prepared_candidates
        prepared_trials.append(prepared_trial)
    prepared["trials"] = prepared_trials
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(prepared, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--audio-dir", type=Path, required=True)
    parser.add_argument("--target-voice", default="Tingting")
    args = parser.parse_args()
    prepare_spec(
        args.input,
        args.output,
        args.audio_dir,
        target_voice=args.target_voice,
    )
    print(args.output)


if __name__ == "__main__":
    main()
