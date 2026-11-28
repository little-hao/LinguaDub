from __future__ import annotations

import os
import resource
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProcessResult:
    command: list[str]
    returncode: int
    elapsed_seconds: float
    peak_rss_bytes: int
    stdout: str
    stderr: str


class ProcessError(RuntimeError):
    def __init__(self, result: ProcessResult):
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "unknown error"
        super().__init__(f"command failed ({result.returncode}): {detail}")
        self.result = result


class ProcessCancelled(RuntimeError):
    """Raised after a running child process is terminated by a job cancel request."""


def run_process(
    command: list[str],
    *,
    log_path: Path | None = None,
    cancel_path: Path | None = None,
) -> ProcessResult:
    if cancel_path is not None and cancel_path.exists():
        raise ProcessCancelled(f"job was cancelled before command start: {' '.join(command[:2])}")
    before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    started = time.monotonic()
    with (
        tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stdout_file,
        tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr_file,
    ):
        process = subprocess.Popen(
            command,
            text=True,
            stdout=stdout_file,
            stderr=stderr_file,
            start_new_session=True,
        )
        cancelled = False
        while process.poll() is None:
            if cancel_path is not None and cancel_path.exists():
                cancelled = True
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                break
            time.sleep(0.2)
        stdout_file.seek(0)
        stderr_file.seek(0)
        stdout = stdout_file.read()
        stderr = stderr_file.read()
    elapsed = time.monotonic() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    result = ProcessResult(
        command=command,
        returncode=process.returncode,
        elapsed_seconds=elapsed,
        peak_rss_bytes=max(0, after - before),
        stdout=stdout,
        stderr=stderr,
    )
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            f"$ {' '.join(command)}\n\n[stdout]\n{result.stdout}\n[stderr]\n{result.stderr}",
            encoding="utf-8",
        )
    if cancelled:
        raise ProcessCancelled(f"job cancellation terminated: {' '.join(command[:2])}")
    if process.returncode != 0:
        raise ProcessError(result)
    return result

