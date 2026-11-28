from pathlib import Path

import pytest

from linguadub.resources import directory_size, ensure_disk_headroom, parse_memory_free_percentage


def test_parse_memory_free_percentage() -> None:
    output = "System-wide memory free percentage: 37%\n"
    assert parse_memory_free_percentage(output) == 37
    assert parse_memory_free_percentage("unknown") is None


def test_directory_size_and_disk_reserve(tmp_path: Path) -> None:
    (tmp_path / "one.bin").write_bytes(b"1234")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "two.bin").write_bytes(b"567")
    assert directory_size(tmp_path) == 7
    free = ensure_disk_headroom(tmp_path, minimum_free_bytes=1)
    with pytest.raises(RuntimeError, match="insufficient disk space"):
        ensure_disk_headroom(tmp_path, minimum_free_bytes=free + 1)

