import json
from pathlib import Path

from linguadub.files import atomic_write_json, sha256_file


def test_atomic_json_and_sha256(tmp_path: Path) -> None:
    path = tmp_path / "data.json"
    atomic_write_json(path, {"text": "中文"})
    assert json.loads(path.read_text(encoding="utf-8")) == {"text": "中文"}
    assert len(sha256_file(path)) == 64

