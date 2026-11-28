from __future__ import annotations

import csv
import json
import math
import random
import re
import secrets
import shutil
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median, stdev
from typing import Any

from linguadub.evaluation_ui import render_evaluator_html
from linguadub.files import atomic_write_json, sha256_file
from linguadub.process import run_process

AUTHORIZATIONS = {"self", "explicit", "licensed", "synthetic"}
SCORE_FIELDS = (
    "evaluator_id",
    "listening_device",
    "trial_id",
    "similarity_A",
    "naturalness_A",
    "intelligibility_A",
    "similarity_B",
    "naturalness_B",
    "intelligibility_B",
    "preference",
    "confidence",
    "defects_A",
    "defects_B",
    "comments",
)

METRICS = ("similarity", "naturalness", "intelligibility")
LISTENING_DEVICES = {"headphones", "earbuds", "speakers", "unspecified"}
DEFECT_TAGS = {
    "pronunciation",
    "robotic",
    "timbre_drift",
    "prosody",
    "tempo",
    "noise",
    "clipping",
    "dropout",
    "other",
    "none",
}
DEFAULT_NORMALIZATION_LUFS = -20.0
NORMALIZATION_TRUE_PEAK_DBFS = -2.0
RUBRIC = {
    "similarity": {
        "1": "Clearly a different speaker",
        "2": "Mostly different; only broad vocal traits match",
        "3": "Partly similar but identity or timbre drifts",
        "4": "Likely the same speaker with minor drift",
        "5": "Highly convincing same-speaker identity",
    },
    "naturalness": {
        "1": "Unusable, heavily robotic, or distorted",
        "2": "Frequent artifacts or strongly unnatural rhythm",
        "3": "Understandable with clearly noticeable artifacts",
        "4": "Mostly natural with only minor artifacts",
        "5": "Natural and continuous human-like speech",
    },
    "intelligibility": {
        "1": "Almost none of the target sentence is understandable",
        "2": "Large portions are unclear or wrong",
        "3": "Main meaning is understandable with several errors",
        "4": "Nearly all content is clear with a minor error",
        "5": "Every word is clear and correct",
    },
}
PROTOCOL = [
    "Use the same quiet listening environment and device for every trial.",
    "Listen to the reference first, then compare A and B at a fixed volume.",
    "Judge speaker identity separately from pronunciation and audio naturalness.",
    "Do not infer or discuss the source of A or B before submission.",
    "Complete every trial once and do not open the private key.",
]
INSTRUCTIONS_TEXT = """LinguaDub 匿名音色评价 v2

目标
将 A、B 分别与参考音比较，只根据听感评分，不猜测生成来源。

试听流程
1. 在安静环境中完成所有试验，全程使用同一副耳机、耳塞或音箱。
2. 先听参考音，再以固定的舒适音量听 A 和 B。
3. 可以重听，但只按实际听感评分，不按预期评分。
4. “像不像同一个人”与“说得自不自然”必须分开判断。
5. 每个试验只填写一次，必须完成全部试验；不得查看 private_key.json。

音色相似度（similarity_A/B）
1 = 明显是不同说话人
2 = 大部分不像，只有音高范围等宽泛特征相似
3 = 部分相似，但身份感或音色有明显漂移
4 = 很可能是同一说话人，只有轻微音色或口音漂移
5 = 很有说服力地呈现为同一说话人

自然度（naturalness_A/B）
1 = 不可用，严重机械感或失真
2 = 频繁出现伪影，或节奏明显不自然
3 = 可听懂，但伪影、停顿或韵律问题明显
4 = 整体自然，只有轻微伪影
5 = 连续、自然，接近真人语音

可懂度（intelligibility_A/B）
1 = 几乎无法听懂目标文本
2 = 大量内容不清楚或错误
3 = 主要意思可理解，但有多处错误
4 = 几乎全部清晰，只有一处轻微错误
5 = 每个字词都清晰正确

其他字段
- listening_device：headphones（耳机）、earbuds（耳塞）或 speakers（音箱）
- preference：A、B 或 tie（持平）
- confidence：1=低，2=中，3=高
- defects_A/B：用英文逗号分隔，可选 pronunciation、robotic、timbre_drift、
  prosody、tempo、noise、clipping、dropout、other 或 none
- comments：可选的简短听感证据，不得猜测或写出生成来源
"""


def _read_spec(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("authorization") not in AUTHORIZATIONS:
        raise ValueError("authorization must be self, explicit, licensed, or synthetic")
    reference = Path(data.get("reference_audio", "")).expanduser().resolve()
    if not reference.is_file():
        raise FileNotFoundError(f"reference audio not found: {reference}")
    reference_language = str(data.get("reference_language", "")).strip().lower()
    reference_text = str(data.get("reference_text", "")).strip()
    if reference_language and not reference_text:
        raise ValueError("reference_text is required when reference_language is set")
    if reference_language == "ja" and not re.search(r"[\u3040-\u30ff]", reference_text):
        raise ValueError("Japanese reference_text must contain kana")
    normalization_lufs = data.get("normalization_lufs", DEFAULT_NORMALIZATION_LUFS)
    if isinstance(normalization_lufs, bool) or not isinstance(normalization_lufs, (int, float)):
        raise TypeError("normalization_lufs must be a number from -40 to -10")
    normalization_lufs = float(normalization_lufs)
    if not math.isfinite(normalization_lufs) or not -40 <= normalization_lufs <= -10:
        raise ValueError("normalization_lufs must be a number from -40 to -10")
    trials = data.get("trials")
    if not isinstance(trials, list) or not trials:
        raise ValueError("evaluation spec must contain at least one trial")
    seen: set[str] = set()
    for trial in trials:
        trial_id = str(trial.get("id", "")).strip()
        if not trial_id or trial_id in seen:
            raise ValueError("trial IDs must be non-empty and unique")
        seen.add(trial_id)
        if not str(trial.get("text", "")).strip():
            raise ValueError(f"trial text is empty: {trial_id}")
        candidates = trial.get("candidates")
        if not isinstance(candidates, dict) or len(candidates) != 2:
            raise ValueError(f"trial {trial_id} must contain exactly two candidates")
        for backend, candidate in candidates.items():
            if not str(backend).strip():
                raise ValueError(f"trial {trial_id} has an empty backend name")
            candidate_path = Path(candidate).expanduser().resolve()
            if not candidate_path.is_file():
                raise FileNotFoundError(f"candidate audio not found: {candidate_path}")
    data["reference_audio"] = str(reference)
    data["normalization_lufs"] = normalization_lufs
    return data


def create_voice_evaluation(
    spec_path: Path,
    output_dir: Path,
    *,
    seed: int | None = None,
    ffmpeg: str | None = None,
) -> tuple[Path, Path, Path]:
    spec = _read_spec(spec_path)
    output_dir = output_dir.expanduser().resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise RuntimeError(f"evaluation directory is not empty: {output_dir}")
    package_dir = output_dir / "package"
    audio_dir = package_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    actual_seed = seed if seed is not None else secrets.randbits(64)
    rng = random.Random(actual_seed)
    normalization_lufs = float(spec["normalization_lufs"])
    reference_source = Path(spec["reference_audio"])
    reference_target = audio_dir / "reference.wav"
    _prepare_audio(
        reference_source,
        reference_target,
        ffmpeg=ffmpeg,
        log_path=output_dir / "normalization" / "reference.log",
        integrated_lufs=normalization_lufs,
    )

    public_trials: list[dict[str, Any]] = []
    private_trials: dict[str, dict[str, Any]] = {}
    for index, trial in enumerate(spec["trials"], start=1):
        trial_id = str(trial["id"])
        candidate_items = list(trial["candidates"].items())
        rng.shuffle(candidate_items)
        public_candidates: list[dict[str, str]] = []
        private_labels: dict[str, Any] = {}
        for label, (backend, source_value) in zip(("A", "B"), candidate_items, strict=True):
            source = Path(source_value).expanduser().resolve()
            filename = f"trial-{index:03d}-{label}.wav"
            target = audio_dir / filename
            _prepare_audio(
                source,
                target,
                ffmpeg=ffmpeg,
                log_path=output_dir / "normalization" / f"trial-{index:03d}-{label}.log",
                integrated_lufs=normalization_lufs,
            )
            public_candidates.append(
                {
                    "label": label,
                    "audio": f"audio/{filename}",
                    "sha256": sha256_file(target),
                }
            )
            private_labels[label] = {
                "backend": backend,
                "source_path": str(source),
                "source_sha256": sha256_file(source),
            }
        public_trials.append(
            {
                "id": trial_id,
                "text": str(trial["text"]),
                "reference_audio": f"audio/{reference_target.name}",
                "candidates": public_candidates,
            }
        )
        private_trials[trial_id] = private_labels

    created_at = datetime.now(UTC).isoformat()
    manifest = {
        "schema_version": 2,
        "created_at": created_at,
        "authorization": spec["authorization"],
        "material_note": spec.get("material_note", ""),
        "reference_language": spec.get("reference_language"),
        "reference_text": spec.get("reference_text"),
        "target_language": spec.get("target_language"),
        "blind": True,
        "trial_count": len(public_trials),
        "score_scale": "anchored ordinal scale from 1 to 5",
        "rubric": RUBRIC,
        "protocol": PROTOCOL,
        "allowed_defect_tags": sorted(DEFECT_TAGS),
        "audio_normalization": {
            "enabled": ffmpeg is not None,
            "sample_rate_hz": 24000 if ffmpeg is not None else None,
            "channels": 1 if ffmpeg is not None else None,
            "integrated_lufs": normalization_lufs if ffmpeg is not None else None,
            "true_peak_dbfs": NORMALIZATION_TRUE_PEAK_DBFS if ffmpeg is not None else None,
        },
        "trials": public_trials,
    }
    key = {
        "schema_version": 2,
        "created_at": created_at,
        "seed": actual_seed,
        "reference_source": str(reference_source),
        "reference_sha256": sha256_file(reference_source),
        "trials": private_trials,
    }
    manifest_path = package_dir / "manifest.json"
    key_path = output_dir / "private_key.json"
    scorecard_path = package_dir / "scorecard.tsv"
    atomic_write_json(manifest_path, manifest)
    atomic_write_json(key_path, key)
    with scorecard_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_FIELDS, delimiter="\t")
        writer.writeheader()
        for trial in public_trials:
            writer.writerow({"trial_id": trial["id"]})
    (package_dir / "INSTRUCTIONS.txt").write_text(INSTRUCTIONS_TEXT, encoding="utf-8")
    (package_dir / "evaluate.html").write_text(
        render_evaluator_html(manifest, SCORE_FIELDS), encoding="utf-8"
    )
    return manifest_path, key_path, scorecard_path


def _prepare_audio(
    source: Path,
    target: Path,
    *,
    ffmpeg: str | None,
    log_path: Path,
    integrated_lufs: float = DEFAULT_NORMALIZATION_LUFS,
) -> None:
    if ffmpeg is None:
        shutil.copy2(source, target)
        return
    target_lufs = f"{integrated_lufs:g}"
    true_peak = f"{NORMALIZATION_TRUE_PEAK_DBFS:g}"
    measure = run_process(
        [
            ffmpeg,
            "-i",
            str(source),
            "-af",
            f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=7:print_format=json",
            "-f",
            "null",
            "-",
        ],
        log_path=log_path.with_name(f"{log_path.stem}_measure{log_path.suffix}"),
    )
    matches = re.findall(r"\{\s*\"input_i\".*?\}", measure.stderr, flags=re.DOTALL)
    if not matches:
        raise RuntimeError("unable to parse voice evaluation loudness measurement")
    measured = json.loads(matches[-1])
    loudnorm = (
        f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=7:linear=true:"
        f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
        f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
        f"offset={measured['target_offset']}"
    )
    run_process(
        [
            ffmpeg,
            "-y",
            "-i",
            str(source),
            "-af",
            loudnorm,
            "-ar",
            "24000",
            "-ac",
            "1",
            str(target),
        ],
        log_path=log_path,
    )


def _score(value: str | None, field: str) -> int:
    try:
        parsed = int(value or "")
    except ValueError as exc:
        raise ValueError(f"{field} must be an integer from 1 to 5") from exc
    if not 1 <= parsed <= 5:
        raise ValueError(f"{field} must be an integer from 1 to 5")
    return parsed


def _confidence(value: str | None) -> int:
    raw = (value or "").strip()
    if not raw:
        return 3
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError("confidence must be an integer from 1 to 3") from exc
    if not 1 <= parsed <= 3:
        raise ValueError("confidence must be an integer from 1 to 3")
    return parsed


def _listening_device(value: str | None) -> str:
    device = (value or "unspecified").strip().lower() or "unspecified"
    if device not in LISTENING_DEVICES:
        raise ValueError(
            "listening_device must be headphones, earbuds, speakers, or unspecified"
        )
    return device


def _defects(value: str | None) -> set[str]:
    raw = (value or "").strip().lower()
    if not raw:
        return set()
    tags = {tag for tag in re.split(r"[,;\s]+", raw) if tag}
    unknown = tags - DEFECT_TAGS
    if unknown:
        raise ValueError(f"unknown defect tags: {sorted(unknown)}")
    if "none" in tags and len(tags) > 1:
        raise ValueError("defect tag 'none' cannot be combined with other tags")
    return set() if tags == {"none"} else tags


def _t_critical_95(degrees_of_freedom: int) -> float:
    table = {
        1: 12.706,
        2: 4.303,
        3: 3.182,
        4: 2.776,
        5: 2.571,
        6: 2.447,
        7: 2.365,
        8: 2.306,
        9: 2.262,
        10: 2.228,
        15: 2.131,
        20: 2.086,
        30: 2.042,
    }
    for upper_bound, critical in table.items():
        if degrees_of_freedom <= upper_bound:
            return critical
    return 1.96


def _metric_summary(
    scores: list[int], evaluator_groups: dict[str, list[int]]
) -> dict[str, Any]:
    deviation = stdev(scores) if len(scores) > 1 else 0.0
    average = mean(scores)
    evaluator_means = [mean(group) for group in evaluator_groups.values()]
    if len(evaluator_means) > 1:
        evaluator_deviation = stdev(evaluator_means)
        margin = (
            _t_critical_95(len(evaluator_means) - 1)
            * evaluator_deviation
            / math.sqrt(len(evaluator_means))
        )
    else:
        margin = 0.0
    return {
        "mean": round(average, 3),
        "median": median(scores),
        "standard_deviation": round(deviation, 3),
        "confidence_interval_95": [
            round(max(1.0, average - margin), 3),
            round(min(5.0, average + margin), 3),
        ],
        "confidence_interval_unit": "evaluator_mean",
        "minimum": min(scores),
        "maximum": max(scores),
        "count": len(scores),
    }


def _agreement_summary(groups: dict[str, list[int]]) -> dict[str, Any]:
    pair_count = 0
    within_one = 0
    deviations: list[float] = []
    for scores in groups.values():
        if len(scores) > 1:
            deviations.append(stdev(scores))
        for left_index, left in enumerate(scores):
            for right in scores[left_index + 1 :]:
                pair_count += 1
                if abs(left - right) <= 1:
                    within_one += 1
    return {
        "within_one_point_rate": (
            round(within_one / pair_count, 3) if pair_count else None
        ),
        "mean_trial_standard_deviation": (
            round(mean(deviations), 3) if deviations else None
        ),
        "pair_count": pair_count,
    }


def score_voice_evaluation(
    evaluation_dir: Path,
    scorecards: list[Path],
    *,
    minimum_evaluators: int = 3,
) -> dict[str, Any]:
    evaluation_dir = evaluation_dir.expanduser().resolve()
    manifest = json.loads(
        (evaluation_dir / "package" / "manifest.json").read_text(encoding="utf-8")
    )
    key = json.loads((evaluation_dir / "private_key.json").read_text(encoding="utf-8"))
    trial_ids = {trial["id"] for trial in manifest["trials"]}
    rows: list[dict[str, str]] = []
    unique: set[tuple[str, str]] = set()
    for scorecard in scorecards:
        with scorecard.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                evaluator = (row.get("evaluator_id") or "").strip()
                trial_id = (row.get("trial_id") or "").strip()
                if not evaluator or trial_id not in trial_ids:
                    raise ValueError("every score row needs a valid evaluator_id and trial_id")
                identity = (evaluator, trial_id)
                if identity in unique:
                    raise ValueError(f"duplicate evaluator/trial row: {evaluator}/{trial_id}")
                unique.add(identity)
                rows.append(row)
    if not rows:
        raise ValueError("no completed score rows found")

    evaluator_trials: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        evaluator_trials[row["evaluator_id"].strip()].add(row["trial_id"].strip())
    for evaluator, completed in evaluator_trials.items():
        if completed != trial_ids:
            missing = sorted(trial_ids - completed)
            raise ValueError(
                f"evaluator {evaluator} must rate every trial; missing: {missing}"
            )

    values: dict[str, dict[str, list[int]]] = defaultdict(
        lambda: defaultdict(list)
    )
    by_trial: dict[str, dict[str, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    by_evaluator: dict[str, dict[str, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    defect_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    preferences: dict[str, int] = defaultdict(int)
    preference_ties = 0
    evaluators: set[str] = set()
    evaluator_devices: dict[str, str] = {}
    confidences: list[int] = []
    pairwise_rows: list[tuple[dict[str, dict[str, int]], str]] = []
    for row in rows:
        evaluator = row["evaluator_id"].strip()
        trial_id = row["trial_id"].strip()
        evaluators.add(evaluator)
        device = _listening_device(row.get("listening_device"))
        previous_device = evaluator_devices.setdefault(evaluator, device)
        if previous_device != device:
            raise ValueError(f"evaluator {evaluator} changed listening_device")
        confidences.append(_confidence(row.get("confidence")))
        preference = (row.get("preference") or "").strip()
        if preference not in {"A", "B", "tie"}:
            raise ValueError("preference must be A, B, or tie")
        mapped_scores: dict[str, dict[str, int]] = defaultdict(dict)
        for label in ("A", "B"):
            backend = key["trials"][trial_id][label]["backend"]
            for defect in _defects(row.get(f"defects_{label}")):
                defect_counts[backend][defect] += 1
            for metric in METRICS:
                score = _score(row.get(f"{metric}_{label}"), metric)
                values[backend][metric].append(score)
                by_trial[backend][metric][trial_id].append(score)
                by_evaluator[backend][metric][evaluator].append(score)
                mapped_scores[backend][metric] = score
            if preference == label:
                preferences[backend] += 1
        if preference == "tie":
            preference_ties += 1
            mapped_preference = "tie"
        else:
            mapped_preference = key["trials"][trial_id][preference]["backend"]
        pairwise_rows.append((mapped_scores, mapped_preference))

    enough = len(evaluators) >= minimum_evaluators
    thresholds = {
        "similarity_mean": 3.5,
        "naturalness_mean": 3.5,
        "intelligibility_mean": 4.0,
        "similarity_minimum_trial_mean": 3.0,
        "naturalness_minimum_trial_mean": 3.0,
        "intelligibility_minimum_trial_mean": 3.5,
    }
    candidates: dict[str, Any] = {}
    for backend, metrics in values.items():
        summary: dict[str, Any] = {}
        reliability_warnings: list[str] = []
        for metric, scores in metrics.items():
            trial_means = {
                trial_id: round(mean(trial_scores), 3)
                for trial_id, trial_scores in by_trial[backend][metric].items()
            }
            agreement = _agreement_summary(by_trial[backend][metric])
            if (
                agreement["within_one_point_rate"] is not None
                and agreement["within_one_point_rate"] < 0.67
            ):
                reliability_warnings.append(metric)
            summary[metric] = {
                **_metric_summary(scores, by_evaluator[backend][metric]),
                "trial_means": trial_means,
                "minimum_trial_mean": min(trial_means.values()),
                "evaluator_means": {
                    evaluator: round(mean(evaluator_scores), 3)
                    for evaluator, evaluator_scores in by_evaluator[backend][
                        metric
                    ].items()
                },
                "agreement": agreement,
            }
        criteria = {
            "similarity_mean": summary["similarity"]["mean"]
            >= thresholds["similarity_mean"],
            "naturalness_mean": summary["naturalness"]["mean"]
            >= thresholds["naturalness_mean"],
            "intelligibility_mean": summary["intelligibility"]["mean"]
            >= thresholds["intelligibility_mean"],
            "similarity_minimum_trial_mean": summary["similarity"][
                "minimum_trial_mean"
            ]
            >= thresholds["similarity_minimum_trial_mean"],
            "naturalness_minimum_trial_mean": summary["naturalness"][
                "minimum_trial_mean"
            ]
            >= thresholds["naturalness_minimum_trial_mean"],
            "intelligibility_minimum_trial_mean": summary["intelligibility"][
                "minimum_trial_mean"
            ]
            >= thresholds["intelligibility_minimum_trial_mean"],
        }
        wins = preferences[backend]
        losses = len(rows) - wins - preference_ties
        candidates[backend] = {
            "metrics": summary,
            "defect_counts": dict(sorted(defect_counts[backend].items())),
            "preference": {
                "wins": wins,
                "losses": losses,
                "ties": preference_ties,
                "win_rate_excluding_ties": (
                    round(wins / (wins + losses), 3) if wins + losses else None
                ),
            },
            "criteria": criteria,
            "reliability_warnings": reliability_warnings,
            "decision": (
                "insufficient_ratings"
                if not enough
                else "pass"
                if all(criteria.values())
                else "fail"
            ),
        }

    backend_names = sorted(candidates)
    pairwise: dict[str, Any] | None = None
    if len(backend_names) == 2:
        first, second = backend_names
        metric_comparisons: dict[str, Any] = {}
        for metric in METRICS:
            deltas = [
                mapped[first][metric] - mapped[second][metric]
                for mapped, _ in pairwise_rows
            ]
            metric_comparisons[metric] = {
                "mean_delta_first_minus_second": round(mean(deltas), 3),
                "median_delta_first_minus_second": median(deltas),
                "first_wins": sum(delta > 0 for delta in deltas),
                "second_wins": sum(delta < 0 for delta in deltas),
                "ties": sum(delta == 0 for delta in deltas),
            }
        pairwise = {
            "first": first,
            "second": second,
            "metrics": metric_comparisons,
            "preference": {
                "first": sum(pref == first for _, pref in pairwise_rows),
                "second": sum(pref == second for _, pref in pairwise_rows),
                "ties": sum(pref == "tie" for _, pref in pairwise_rows),
            },
        }

    confidence_counts = {
        str(level): confidences.count(level) for level in range(1, 4)
    }
    device_counts = {
        device: list(evaluator_devices.values()).count(device)
        for device in sorted(set(evaluator_devices.values()))
    }
    return {
        "schema_version": 2,
        "authorization": manifest["authorization"],
        "evaluator_count": len(evaluators),
        "minimum_evaluators": minimum_evaluators,
        "rating_rows": len(rows),
        "expected_rating_rows": len(evaluators) * len(trial_ids),
        "all_evaluators_complete": True,
        "decision_ready": enough,
        "evaluation_quality": {
            "listening_devices": device_counts,
            "confidence_distribution": confidence_counts,
            "mean_confidence": round(mean(confidences), 3),
        },
        "rubric": manifest.get("rubric", RUBRIC),
        "thresholds": thresholds,
        "candidates": candidates,
        "pairwise": pairwise,
    }


def write_voice_evaluation_report(evaluation_dir: Path, report: dict[str, Any]) -> Path:
    output_dir = evaluation_dir.expanduser().resolve()
    json_output = output_dir / "results.json"
    markdown_output = output_dir / "results.md"
    atomic_write_json(json_output, report)
    markdown_output.write_text(
        _format_voice_evaluation_markdown(report), encoding="utf-8"
    )
    return json_output


def _format_voice_evaluation_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# LinguaDub 音色盲评结果",
        "",
        f"- 评价者：{report['evaluator_count']} / 最低 {report['minimum_evaluators']}",
        f"- 评分行：{report['rating_rows']} / 应有 {report['expected_rating_rows']}",
        f"- 可决策：{'yes' if report['decision_ready'] else 'no'}",
        "",
        "## 候选结果",
        "",
        "| 候选 | 音色均值 | 音色最低句 | 自然度均值 | 自然度最低句 | 可懂度均值 | 偏好胜/负/平 | 结论 |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for backend, candidate in sorted(report["candidates"].items()):
        metrics = candidate["metrics"]
        preference = candidate["preference"]
        safe_backend = str(backend).replace("|", "\\|")
        lines.append(
            f"| {safe_backend} | {metrics['similarity']['mean']:.3f} | "
            f"{metrics['similarity']['minimum_trial_mean']:.3f} | "
            f"{metrics['naturalness']['mean']:.3f} | "
            f"{metrics['naturalness']['minimum_trial_mean']:.3f} | "
            f"{metrics['intelligibility']['mean']:.3f} | "
            f"{preference['wins']}/{preference['losses']}/{preference['ties']} | "
            f"{candidate['decision']} |"
        )
        if candidate["reliability_warnings"]:
            lines.extend(
                [
                    "",
                    f"> {safe_backend} 一致性警告："
                    + ", ".join(candidate["reliability_warnings"]),
                ]
            )
    pairwise = report.get("pairwise")
    if pairwise:
        lines.extend(
            [
                "",
                "## 配对差（前者减后者）",
                "",
                f"{pairwise['first']} − {pairwise['second']}",
                "",
                "| 维度 | 平均差 | 前者胜 | 后者胜 | 持平 |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for metric in METRICS:
            values = pairwise["metrics"][metric]
            lines.append(
                f"| {metric} | {values['mean_delta_first_minus_second']:.3f} | "
                f"{values['first_wins']} | {values['second_wins']} | "
                f"{values['ties']} |"
            )
    lines.extend(
        [
            "",
            "## 评价质量",
            "",
            f"- 试听设备：{report['evaluation_quality']['listening_devices']}",
            f"- 平均置信度：{report['evaluation_quality']['mean_confidence']:.3f}",
            "",
            "详细逐句分数、区间、一致性和伪影计数见 `results.json`。",
            "",
        ]
    )
    return "\n".join(lines)
