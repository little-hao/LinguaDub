from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _positive_int(env_name: str, default: int) -> int:
    raw = os.environ.get(env_name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be an integer") from exc
    if value <= 0:
        raise ValueError(f"{env_name} must be greater than zero")
    return value


def _positive_float(env_name: str, default: float) -> float:
    raw = os.environ.get(env_name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be a number") from exc
    if value <= 0:
        raise ValueError(f"{env_name} must be greater than zero")
    return value


def _tool(env_name: str, executable: str) -> str | None:
    configured = os.environ.get(env_name)
    if configured:
        return str(Path(configured).expanduser().resolve())
    return shutil.which(executable)


def _boolean(env_name: str, default: bool = False) -> bool:
    raw = os.environ.get(env_name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{env_name} must be true or false")


def _mlx_python(mlx_tts: str | None) -> str | None:
    configured = os.environ.get("LINGUADUB_MLX_PYTHON")
    if configured:
        # Python 虚拟环境通常用符号链接指向基础解释器；保留该路径才能加载虚拟环境包。
        return str(Path(configured).expanduser().absolute())
    if mlx_tts:
        sibling = Path(mlx_tts).expanduser().absolute().with_name("python")
        if sibling.exists():
            return str(sibling.absolute())
    return None


@dataclass(frozen=True)
class Settings:
    project_root: Path = PROJECT_ROOT
    jobs_root: Path = PROJECT_ROOT / "jobs"
    database_path: Path = PROJECT_ROOT / "jobs.sqlite3"
    ffmpeg: str | None = _tool("LINGUADUB_FFMPEG", "ffmpeg")
    ffprobe: str | None = _tool("LINGUADUB_FFPROBE", "ffprobe")
    whisper: str | None = _tool("LINGUADUB_WHISPER", "whisper-cli")
    whisper_model: str | None = os.environ.get("LINGUADUB_WHISPER_MODEL")
    mlx_tts: str | None = _tool("LINGUADUB_MLX_TTS", "mlx_audio.tts.generate")
    mlx_python: str | None = _mlx_python(mlx_tts)
    qwen_model: str = os.environ.get(
        "LINGUADUB_QWEN_MODEL", "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit"
    )
    translation_base_url: str | None = os.environ.get("LINGUADUB_TRANSLATION_BASE_URL")
    translation_model: str | None = os.environ.get("LINGUADUB_TRANSLATION_MODEL")
    translation_timeout_seconds: int = _positive_int(
        "LINGUADUB_TRANSLATION_TIMEOUT_SECONDS", 120
    )
    translation_max_attempts: int = _positive_int("LINGUADUB_TRANSLATION_MAX_ATTEMPTS", 2)
    translation_disable_thinking: bool = _boolean(
        "LINGUADUB_TRANSLATION_DISABLE_THINKING"
    )
    translation_refine: bool = _boolean("LINGUADUB_TRANSLATION_REFINE")
    translation_chars_per_second: float = _positive_float(
        "LINGUADUB_TRANSLATION_CHARS_PER_SECOND", 4.2
    )
    asr_chunk_seconds: int = _positive_int("LINGUADUB_ASR_CHUNK_SECONDS", 300)
    asr_chunk_overlap_seconds: int = _positive_int(
        "LINGUADUB_ASR_CHUNK_OVERLAP_SECONDS", 5
    )
    minimum_free_bytes: int = _positive_int(
        "LINGUADUB_MINIMUM_FREE_GIB", 8
    ) * 1024**3
    maximum_job_bytes: int = _positive_int("LINGUADUB_MAXIMUM_JOB_GIB", 50) * 1024**3

    @classmethod
    def from_env(cls) -> Settings:
        root = Path(os.environ.get("LINGUADUB_HOME", PROJECT_ROOT)).expanduser().resolve()
        mlx_tts = _tool("LINGUADUB_MLX_TTS", "mlx_audio.tts.generate")
        return cls(
            project_root=root,
            jobs_root=root / "jobs",
            database_path=root / "jobs.sqlite3",
            ffmpeg=_tool("LINGUADUB_FFMPEG", "ffmpeg"),
            ffprobe=_tool("LINGUADUB_FFPROBE", "ffprobe"),
            whisper=_tool("LINGUADUB_WHISPER", "whisper-cli"),
            whisper_model=os.environ.get("LINGUADUB_WHISPER_MODEL"),
            mlx_tts=mlx_tts,
            mlx_python=_mlx_python(mlx_tts),
            qwen_model=os.environ.get(
                "LINGUADUB_QWEN_MODEL", "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit"
            ),
            translation_base_url=os.environ.get("LINGUADUB_TRANSLATION_BASE_URL"),
            translation_model=os.environ.get("LINGUADUB_TRANSLATION_MODEL"),
            translation_timeout_seconds=_positive_int(
                "LINGUADUB_TRANSLATION_TIMEOUT_SECONDS", 120
            ),
            translation_max_attempts=_positive_int(
                "LINGUADUB_TRANSLATION_MAX_ATTEMPTS", 2
            ),
            translation_disable_thinking=_boolean(
                "LINGUADUB_TRANSLATION_DISABLE_THINKING"
            ),
            translation_refine=_boolean("LINGUADUB_TRANSLATION_REFINE"),
            translation_chars_per_second=_positive_float(
                "LINGUADUB_TRANSLATION_CHARS_PER_SECOND", 4.2
            ),
            asr_chunk_seconds=_positive_int("LINGUADUB_ASR_CHUNK_SECONDS", 300),
            asr_chunk_overlap_seconds=_positive_int(
                "LINGUADUB_ASR_CHUNK_OVERLAP_SECONDS", 5
            ),
            minimum_free_bytes=_positive_int("LINGUADUB_MINIMUM_FREE_GIB", 8) * 1024**3,
            maximum_job_bytes=_positive_int("LINGUADUB_MAXIMUM_JOB_GIB", 50) * 1024**3,
        )

