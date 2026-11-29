from pathlib import Path

import pytest

from linguadub.settings import Settings, _mlx_python


def test_mlx_python_preserves_configured_virtualenv_symlink(
    tmp_path: Path, monkeypatch
) -> None:
    base_python = tmp_path / "base-python"
    base_python.write_text("", encoding="utf-8")
    virtualenv = tmp_path / "venv" / "bin"
    virtualenv.mkdir(parents=True)
    virtualenv_python = virtualenv / "python"
    virtualenv_python.symlink_to(base_python)
    monkeypatch.setenv("LINGUADUB_MLX_PYTHON", str(virtualenv_python))

    assert _mlx_python(None) == str(virtualenv_python)
    assert _mlx_python(None) != str(base_python)


def test_mlx_python_uses_sibling_of_tts_entrypoint(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("LINGUADUB_MLX_PYTHON", raising=False)
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    tts = bin_dir / "mlx_audio.tts.generate"
    tts.write_text("", encoding="utf-8")
    python = bin_dir / "python"
    python.write_text("", encoding="utf-8")

    assert _mlx_python(str(tts)) == str(python)


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_translation_disable_thinking_accepts_true_values(
    tmp_path: Path, monkeypatch, value: str
) -> None:
    monkeypatch.setenv("LINGUADUB_HOME", str(tmp_path))
    monkeypatch.setenv("LINGUADUB_TRANSLATION_DISABLE_THINKING", value)

    assert Settings.from_env().translation_disable_thinking is True


def test_translation_disable_thinking_rejects_unknown_value(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("LINGUADUB_HOME", str(tmp_path))
    monkeypatch.setenv("LINGUADUB_TRANSLATION_DISABLE_THINKING", "maybe")

    with pytest.raises(ValueError, match="must be true or false"):
        Settings.from_env()


def test_translation_chars_per_second_from_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LINGUADUB_HOME", str(tmp_path))
    monkeypatch.setenv("LINGUADUB_TRANSLATION_CHARS_PER_SECOND", "3.8")

    assert Settings.from_env().translation_chars_per_second == 3.8


def test_translation_chars_per_second_must_be_positive(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("LINGUADUB_HOME", str(tmp_path))
    monkeypatch.setenv("LINGUADUB_TRANSLATION_CHARS_PER_SECOND", "0")

    with pytest.raises(ValueError, match="must be greater than zero"):
        Settings.from_env()
