#!/usr/bin/env python3
"""对本机 OpenAI-compatible 服务执行可复现的英日到中文翻译基准。"""

from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


def _edit_distance(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left, 1):
        current = [left_index]
        for right_index, right_char in enumerate(right, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[right_index] + 1,
                    previous[right_index - 1] + (left_char != right_char),
                )
            )
        previous = current
    return previous[-1]


def _normalize(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z\u3400-\u9fff]+", "", text).lower()


def _reference_cer(hypothesis: str, reference: str) -> float:
    normalized_reference = _normalize(reference)
    normalized_hypothesis = _normalize(hypothesis)
    return _edit_distance(normalized_hypothesis, normalized_reference) / max(
        len(normalized_reference), 1
    )


def _swap_used_mb() -> float | None:
    try:
        output = subprocess.run(
            ["sysctl", "vm.swapusage"],
            text=True,
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"used = ([0-9.]+)M", output)
    return float(match.group(1)) if match else None


def _memory_free_percent() -> int | None:
    try:
        output = subprocess.run(
            ["memory_pressure", "-Q"],
            text=True,
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"free percentage: (\d+)%", output)
    return int(match.group(1)) if match else None


class RssSampler:
    def __init__(self, pid: int | None):
        self.pid = pid
        self.peak_bytes = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self.pid is None:
            return
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()

    def stop(self) -> int | None:
        if self.pid is None:
            return None
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        return self.peak_bytes

    def _sample(self) -> None:
        while not self._stop.wait(0.1):
            try:
                output = subprocess.run(
                    ["ps", "-o", "rss=", "-p", str(self.pid)],
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=2,
                ).stdout.strip()
                self.peak_bytes = max(self.peak_bytes, int(output) * 1024)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass


def _translate_batch(
    endpoint: str,
    model: str,
    language: str,
    cases: list[dict[str, Any]],
    timeout: int,
) -> tuple[dict[str, str], dict[str, Any], float]:
    items = [
        {"id": case["id"], "text": case["source_text"], "duration_ms": 3000}
        for case in cases
    ]
    user_content = json.dumps(
        {"source_language": language, "target_language": "zh-CN", "items": items},
        ensure_ascii=False,
    )
    body = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是字幕翻译器。把英语或日语逐条翻译为简体中文，保留专有名词、数字和语气，"
                    "并尽量适合原时长配音。只返回 JSON："
                    '{"translations":[{"id":"原ID","text":"中文"}]}。'
                ),
            },
            {"role": "user", "content": f"{user_content}\n/no_think"},
        ],
    }
    request = Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    with urlopen(request, timeout=timeout) as response:
        response_payload = json.loads(response.read().decode())
    elapsed = time.perf_counter() - started
    content = response_payload["choices"][0]["message"]["content"]
    translations_payload = json.loads(content)
    translations = {
        row["id"]: row["text"].strip() for row in translations_payload["translations"]
    }
    expected = {case["id"] for case in cases}
    if set(translations) != expected:
        raise RuntimeError(f"{language} response IDs do not match benchmark cases")
    return translations, response_payload.get("usage", {}), elapsed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:18080/v1")
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--cases", type=Path, default=Path("benchmarks/translation_cases.json")
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--server-pid", type=int)
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()

    cases_payload = json.loads(args.cases.read_text(encoding="utf-8"))
    all_cases = cases_payload["cases"]
    sampler = RssSampler(args.server_pid)
    before = {
        "swap_used_mb": _swap_used_mb(),
        "memory_free_percent": _memory_free_percent(),
    }
    sampler.start()
    batches: dict[str, Any] = {}
    evaluated: list[dict[str, Any]] = []
    try:
        for language in ("en", "ja"):
            language_cases = [
                case for case in all_cases if case["source_language"] == language
            ]
            translated, usage, elapsed = _translate_batch(
                f"{args.base_url.rstrip('/')}/chat/completions",
                args.model,
                language,
                language_cases,
                args.timeout,
            )
            batches[language] = {
                "case_count": len(language_cases),
                "elapsed_seconds": round(elapsed, 4),
                "usage": usage,
            }
            for case in language_cases:
                output = translated[case["id"]]
                required_terms = case.get("required_terms", [])
                evaluated.append(
                    {
                        **case,
                        "output_zh": output,
                        "reference_cer": round(
                            _reference_cer(output, case["reference_zh"]), 4
                        ),
                        "required_terms_found": {
                            term: term in output for term in required_terms
                        },
                        "required_terms_passed": all(
                            term in output for term in required_terms
                        ),
                    }
                )
    finally:
        peak_rss = sampler.stop()
    after = {
        "swap_used_mb": _swap_used_mb(),
        "memory_free_percent": _memory_free_percent(),
    }
    summary: dict[str, Any] = {}
    for language in ("en", "ja"):
        selected = [row for row in evaluated if row["source_language"] == language]
        summary[language] = {
            "case_count": len(selected),
            "mean_reference_cer": round(
                sum(row["reference_cer"] for row in selected) / len(selected), 4
            ),
            "required_terms_pass_rate": round(
                sum(row["required_terms_passed"] for row in selected) / len(selected), 4
            ),
        }
    result = {
        "schema_version": 1,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "model": args.model,
        "endpoint": args.base_url,
        "thinking_disabled": True,
        "resource_before": before,
        "resource_after": after,
        "server_peak_rss_bytes": peak_rss,
        "batches": batches,
        "summary": summary,
        "cases": evaluated,
        "limitations": [
            "reference_cer 仅比较单一参考译文字符差异，不等同于翻译语义质量。",
            "required_terms_pass_rate 只检查指定字符串是否保留。",
            "正式结论仍需人工逐句评价准确性、流畅度、字幕简洁度和可配音性。",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(args.output)


if __name__ == "__main__":
    main()
