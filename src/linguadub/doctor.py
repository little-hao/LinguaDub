from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from linguadub.settings import Settings
from linguadub.translation import normalize_local_base_url


def _version(command: list[str]) -> str | None:
    try:
        result = subprocess.run(command, text=True, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = (result.stdout or result.stderr).strip().splitlines()
    return output[0] if output else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def diagnose(settings: Settings) -> dict[str, Any]:
    model_path = Path(settings.whisper_model).expanduser().resolve() if settings.whisper_model else None
    disk = shutil.disk_usage(settings.project_root)
    translation_url_safe = False
    if settings.translation_base_url:
        try:
            normalize_local_base_url(settings.translation_base_url)
            translation_url_safe = True
        except ValueError:
            pass
    checks: dict[str, Any] = {
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
        },
        "disk": {
            "free_bytes": disk.free,
            "free_gib": round(disk.free / 1024**3, 2),
            "minimum_free_gib": round(settings.minimum_free_bytes / 1024**3, 2),
            "maximum_job_gib": round(settings.maximum_job_bytes / 1024**3, 2),
            "ok": disk.free >= settings.minimum_free_bytes,
        },
        "asr_chunk_seconds": settings.asr_chunk_seconds,
        "asr_chunk_overlap_seconds": settings.asr_chunk_overlap_seconds,
        "japanese_qwen_clone_mode": "speaker_embedding_with_cer_gate",
        "tools": {
            "ffmpeg": {"path": settings.ffmpeg, "version": _version([settings.ffmpeg, "-version"]) if settings.ffmpeg else None},
            "ffprobe": {"path": settings.ffprobe, "version": _version([settings.ffprobe, "-version"]) if settings.ffprobe else None},
            "whisper": {"path": settings.whisper, "version": _version([settings.whisper, "--version"]) if settings.whisper else None},
            "mlx_tts": {
                "path": settings.mlx_tts,
                "version": _version([settings.mlx_tts, "--help"]) if settings.mlx_tts else None,
            },
            "mlx_python": {
                "path": settings.mlx_python,
                "version": _version([settings.mlx_python, "--version"])
                if settings.mlx_python
                else None,
            },
        },
        "whisper_model": {
            "path": str(model_path) if model_path else None,
            "exists": bool(model_path and model_path.exists()),
            "size_bytes": model_path.stat().st_size if model_path and model_path.exists() else None,
            "sha256": _sha256(model_path) if model_path and model_path.exists() else None,
        },
        "translation": {
            "backend": "local-openai",
            "base_url": settings.translation_base_url,
            "model": settings.translation_model,
            "timeout_seconds": settings.translation_timeout_seconds,
            "max_attempts": settings.translation_max_attempts,
            "disable_thinking": settings.translation_disable_thinking,
            "refine": settings.translation_refine,
            "chars_per_second": settings.translation_chars_per_second,
            "loopback_safe": translation_url_safe,
            "human_approval_required": True,
        },
    }
    if platform.system() == "Darwin":
        checks["memory_pressure"] = _version(["memory_pressure", "-Q"])
        checks["swap"] = _version(["sysctl", "vm.swapusage"])
    required_ok = all(settings_tool is not None for settings_tool in (settings.ffmpeg, settings.ffprobe))
    checks["ready_for_media"] = required_ok and checks["disk"]["ok"]
    checks["ready_for_transcription"] = (
        checks["ready_for_media"]
        and settings.whisper is not None
        and checks["whisper_model"]["exists"]
    )
    checks["ready_for_qwen"] = bool(settings.mlx_tts and settings.mlx_python)
    checks["ready_for_local_translation"] = bool(
        translation_url_safe and settings.translation_model
    )
    return checks


def format_diagnosis(checks: dict[str, Any]) -> str:
    return json.dumps(checks, ensure_ascii=False, indent=2)

