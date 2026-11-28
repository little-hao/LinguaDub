from pathlib import Path

from linguadub.settings import _mlx_python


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
