from __future__ import annotations

import platform
import re
import shutil
import subprocess
from pathlib import Path


def parse_memory_free_percentage(output: str) -> int | None:
    match = re.search(r"System-wide memory free percentage:\s*(\d+)%", output)
    return int(match.group(1)) if match else None


def ensure_memory_headroom(minimum_free_percent: int = 20) -> int | None:
    if platform.system() != "Darwin":
        return None
    result = subprocess.run(
        ["memory_pressure", "-Q"], text=True, capture_output=True, timeout=10, check=False
    )
    free = parse_memory_free_percentage(result.stdout)
    if free is not None and free < minimum_free_percent:
        raise RuntimeError(
            f"system memory free is {free}%; Qwen requires at least {minimum_free_percent}%. "
            "Close large applications and retry"
        )
    return free


def directory_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(entry.stat().st_size for entry in path.rglob("*") if entry.is_file())


def ensure_disk_headroom(
    path: Path,
    *,
    minimum_free_bytes: int,
    estimated_write_bytes: int = 0,
) -> int:
    free = shutil.disk_usage(path).free
    remaining = free - estimated_write_bytes
    if remaining < minimum_free_bytes:
        required_gib = (minimum_free_bytes + estimated_write_bytes) / 1024**3
        free_gib = free / 1024**3
        raise RuntimeError(
            f"insufficient disk space: {free_gib:.2f} GiB free; "
            f"this operation requires {required_gib:.2f} GiB free including reserve"
        )
    return free


def resource_snapshot(path: Path) -> dict[str, int | None]:
    disk = shutil.disk_usage(path)
    snapshot: dict[str, int | None] = {
        "disk_free_bytes": disk.free,
        "memory_free_percent": None,
        "swap_used_bytes": None,
    }
    if platform.system() != "Darwin":
        return snapshot
    memory = subprocess.run(
        ["memory_pressure", "-Q"], text=True, capture_output=True, timeout=10, check=False
    )
    snapshot["memory_free_percent"] = parse_memory_free_percentage(memory.stdout)
    swap = subprocess.run(
        ["sysctl", "vm.swapusage"], text=True, capture_output=True, timeout=10, check=False
    )
    match = re.search(r"used = ([0-9.]+)M", swap.stdout)
    if match:
        snapshot["swap_used_bytes"] = round(float(match.group(1)) * 1024 * 1024)
    return snapshot

