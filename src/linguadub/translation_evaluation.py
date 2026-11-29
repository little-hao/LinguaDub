from __future__ import annotations

import csv
import html
import json
import random
import re
import secrets
import wave
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from linguadub.files import atomic_write_json, sha256_file
from linguadub.voice_evaluation import _prepare_audio

AUTHORIZATIONS = {"self", "explicit", "licensed", "synthetic"}
METRICS = ("adequacy", "naturalness", "concision", "dubbability")
SCORE_FIELDS = (
    "evaluator_id",
    "trial_id",
    "adequacy_A",
    "naturalness_A",
    "concision_A",
    "dubbability_A",
    "adequacy_B",
    "naturalness_B",
    "concision_B",
    "dubbability_B",
    "preference",
    "confidence",
    "defects_A",
    "defects_B",
    "comments",
)
DEFECT_TAGS = {
    "omission",
    "addition",
    "mistranslation",
    "number",
    "proper_noun",
    "tone",
    "grammar",
    "terminology",
    "too_long",
    "too_short",
    "other",
    "none",
}
RUBRIC = {
    "adequacy": {
        "1": "主要意思错误或缺失，无法使用",
        "2": "存在严重误译、漏译或增译",
        "3": "主要意思可理解，但有明显语义问题",
        "4": "语义基本准确，只有轻微偏差",
        "5": "完整、准确地传达原文",
    },
    "naturalness": {
        "1": "中文不通顺或难以理解",
        "2": "多处明显生硬或语法错误",
        "3": "可以理解，但有明显翻译腔",
        "4": "整体自然，只有轻微生硬",
        "5": "自然、流畅，接近人工成稿",
    },
    "concision": {
        "1": "长度严重不适合作为字幕",
        "2": "明显冗长或过度压缩",
        "3": "基本可用，但需要明显精简或补充",
        "4": "长度适合字幕，只有轻微调整",
        "5": "简洁完整，适合直接作为字幕",
    },
    "dubbability": {
        "1": "无法在原语境中自然配音",
        "2": "语序或长度导致明显配音困难",
        "3": "可配音，但需要明显改写",
        "4": "基本适合配音，只有轻微调整",
        "5": "表达自然且节奏适合直接配音",
    },
}
THRESHOLDS = {
    "adequacy": 4.0,
    "naturalness": 3.5,
    "concision": 3.5,
    "dubbability": 3.5,
    "minimum_trial_adequacy": 3.0,
}


def _read_spec(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("authorization") not in AUTHORIZATIONS:
        raise ValueError("authorization must be self, explicit, licensed, or synthetic")
    trials = data.get("trials")
    if not isinstance(trials, list) or not trials:
        raise ValueError("evaluation spec must contain at least one trial")
    seen: set[str] = set()
    candidate_names: set[str] = set()
    for trial in trials:
        trial_id = str(trial.get("id", "")).strip()
        if not trial_id or trial_id in seen:
            raise ValueError("trial IDs must be non-empty and unique")
        seen.add(trial_id)
        language = str(trial.get("source_language", "")).strip().lower()
        if language not in {"en", "ja"}:
            raise ValueError(f"trial {trial_id} source_language must be en or ja")
        if not str(trial.get("source_text", "")).strip():
            raise ValueError(f"trial {trial_id} source_text is empty")
        source_audio = Path(str(trial.get("source_audio", ""))).expanduser().resolve()
        if not source_audio.is_file():
            raise FileNotFoundError(f"trial {trial_id} source_audio not found: {source_audio}")
        trial["source_audio"] = str(source_audio)
        if language == "ja" and not re.search(
            r"[\u3040-\u30ff]", str(trial.get("source_kana", ""))
        ):
            raise ValueError(f"trial {trial_id} Japanese source_kana must contain kana")
        candidates = trial.get("candidates")
        if not isinstance(candidates, dict) or len(candidates) != 2:
            raise ValueError(f"trial {trial_id} must contain exactly two candidates")
        for backend, candidate in candidates.items():
            if not str(backend).strip() or not isinstance(candidate, dict):
                raise ValueError(f"trial {trial_id} candidates must contain named objects")
            text = str(candidate.get("text", "")).strip()
            audio = Path(str(candidate.get("audio", ""))).expanduser().resolve()
            if not text:
                raise ValueError(f"trial {trial_id} candidate text must be non-empty")
            if not audio.is_file():
                raise FileNotFoundError(
                    f"trial {trial_id} candidate audio not found: {audio}"
                )
            candidate["text"] = text
            candidate["audio"] = str(audio)
            candidate_names.add(str(backend).strip())
    material_note = str(data.get("material_note", ""))
    leaked = [
        name
        for name in candidate_names
        if len(name) >= 3 and name.casefold() in material_note.casefold()
    ]
    if leaked:
        raise ValueError("material_note must not reveal candidate names")
    return data


def create_translation_evaluation(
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
    public_trials: list[dict[str, Any]] = []
    private_trials: dict[str, dict[str, str]] = {}
    for index, trial in enumerate(spec["trials"], start=1):
        source_target = audio_dir / f"trial-{index:03d}-source.wav"
        _prepare_audio(
            Path(trial["source_audio"]),
            source_target,
            ffmpeg=ffmpeg,
            log_path=output_dir / "normalization" / f"trial-{index:03d}-source.log",
        )
        source_duration_ms = _duration_ms(source_target) if ffmpeg else None
        candidate_items = list(trial["candidates"].items())
        rng.shuffle(candidate_items)
        public_candidates: list[dict[str, str]] = []
        private_labels: dict[str, str] = {}
        for label, (backend, candidate) in zip(("A", "B"), candidate_items, strict=True):
            candidate_target = audio_dir / f"trial-{index:03d}-{label}.wav"
            _prepare_audio(
                Path(candidate["audio"]),
                candidate_target,
                ffmpeg=ffmpeg,
                log_path=output_dir / "normalization" / f"trial-{index:03d}-{label}.log",
            )
            candidate_duration_ms = _duration_ms(candidate_target) if ffmpeg else None
            public_candidates.append(
                {
                    "label": label,
                    "text": str(candidate["text"]),
                    "audio": f"audio/{candidate_target.name}",
                    "sha256": sha256_file(candidate_target),
                    "duration_ms": candidate_duration_ms,
                    "duration_ratio": round(candidate_duration_ms / source_duration_ms, 4)
                    if source_duration_ms and candidate_duration_ms
                    else None,
                }
            )
            private_labels[label] = str(backend)
        public_trials.append(
            {
                "id": str(trial["id"]),
                "source_language": str(trial["source_language"]),
                "source_text": str(trial["source_text"]),
                "source_kana": trial.get("source_kana"),
                "source_audio": f"audio/{source_target.name}",
                "source_audio_sha256": sha256_file(source_target),
                "source_duration_ms": source_duration_ms,
                "candidates": public_candidates,
            }
        )
        private_trials[str(trial["id"])] = private_labels
    created_at = datetime.now(UTC).isoformat()
    manifest = {
        "schema_version": 1,
        "created_at": created_at,
        "authorization": spec["authorization"],
        "material_note": spec.get("material_note", ""),
        "blind": True,
        "trial_count": len(public_trials),
        "languages": sorted({trial["source_language"] for trial in public_trials}),
        "rubric": RUBRIC,
        "allowed_defect_tags": sorted(DEFECT_TAGS),
        "audio_normalization": {
            "enabled": ffmpeg is not None,
            "sample_rate_hz": 24000 if ffmpeg is not None else None,
            "channels": 1 if ffmpeg is not None else None,
            "integrated_lufs": -20.0 if ffmpeg is not None else None,
            "true_peak_dbfs": -2.0 if ffmpeg is not None else None,
        },
        "trials": public_trials,
    }
    key = {
        "schema_version": 1,
        "created_at": created_at,
        "seed": actual_seed,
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
    (package_dir / "INSTRUCTIONS.txt").write_text(
        _instructions_text(), encoding="utf-8"
    )
    (package_dir / "evaluate.html").write_text(
        _render_html(manifest), encoding="utf-8"
    )
    return manifest_path, key_path, scorecard_path


def _duration_ms(path: Path) -> int | None:
    if path.suffix.lower() != ".wav":
        return None
    try:
        with wave.open(str(path), "rb") as audio:
            return round(audio.getnframes() / audio.getframerate() * 1000)
    except (wave.Error, OSError) as exc:
        raise RuntimeError(f"unable to measure evaluation WAV duration: {path}") from exc


def _instructions_text() -> str:
    return """LinguaDub 匿名翻译评价 v1

1. 先播放源语音，再阅读原文；日语试验同时提供假名。
2. 不猜测 A/B 的模型来源，不查看 private_key.json。
3. 分别播放 A/B 中文音频，并评价语义准确度、中文自然度、字幕简洁度和可配音性，均为 1～5 分。
4. 缺陷标签可选 omission、addition、mistranslation、number、proper_noun、tone、grammar、terminology、too_long、too_short、other 或 none。
5. 所有试验必须完成；评价结果只用于模型选型，不会自动批准具体任务译文。
"""


def _render_html(manifest: dict[str, Any]) -> str:
    manifest_json = json.dumps(manifest, ensure_ascii=False).replace("</", "<\\/")
    fields_json = json.dumps(SCORE_FIELDS, ensure_ascii=False)
    rubric = "".join(
        f"<h3>{html.escape(metric)}</h3><p>"
        + "；".join(f"{score}={html.escape(text)}" for score, text in anchors.items())
        + "</p>"
        for metric, anchors in RUBRIC.items()
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LinguaDub 匿名翻译评价</title><style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:1050px;margin:auto;padding:24px;color:#172033;background:#f4f6f9}}
.card{{background:white;border-radius:12px;padding:20px;margin:18px 0;box-shadow:0 2px 10px #0001}} .source{{font-size:18px;white-space:pre-wrap}}
.candidate{{border-left:4px solid #64748b;padding:8px 14px;margin:14px 0;background:#f8fafc}} label{{display:inline-block;margin:5px 10px 5px 0}} audio{{width:min(100%,560px)}}
select,input,textarea{{font-size:15px;padding:5px}} textarea{{width:95%;min-height:55px}} button{{padding:10px 18px;font-size:16px}}
.error{{color:#b91c1c}} code{{word-break:break-all}}
</style></head><body><h1>LinguaDub 匿名翻译评价</h1>
<p>离线页面；不上传内容。必须完成全部试验后下载 TSV。</p><div class="card">{rubric}</div>
<div class="card"><label>评价者 ID <input id="evaluator" required></label></div><div id="trials"></div>
<p id="error" class="error"></p><button id="download">校验并下载评分表</button>
<script>const manifest={manifest_json}; const fields={fields_json};
const metrics=['adequacy','naturalness','concision','dubbability']; const root=document.getElementById('trials');
for(const trial of manifest.trials){{const card=document.createElement('section');card.className='card';card.dataset.id=trial.id;
let source=`<h2>${{trial.id}} · ${{trial.source_language}}</h2><div class="source">${{escapeHtml(trial.source_text)}}</div><p><strong>源语音</strong></p><audio controls preload="metadata" src="${{trial.source_audio}}"></audio><p>源时长：${{formatDuration(trial.source_duration_ms)}}</p>`;
if(trial.source_kana)source+=`<p>假名：${{escapeHtml(trial.source_kana)}}</p>`; let candidates='';
for(const candidate of trial.candidates){{let scores='';for(const metric of metrics)scores+=`<label>${{metric}} <select data-field="${{metric}}_${{candidate.label}}"><option value="">—</option>${{[1,2,3,4,5].map(v=>`<option>${{v}}</option>`).join('')}}</select></label>`;
candidates+=`<div class="candidate"><h3>候选 ${{candidate.label}}</h3><p>${{escapeHtml(candidate.text)}}</p><audio controls preload="metadata" src="${{candidate.audio}}"></audio><p>时长：${{formatDuration(candidate.duration_ms)}}；相对源语音倍率：${{candidate.duration_ratio??'—'}}</p>${{scores}}<p><label>缺陷 <input data-field="defects_${{candidate.label}}" placeholder="none"></label></p></div>`;}}
card.innerHTML=source+candidates+`<p><label>偏好 <select data-field="preference"><option value="">—</option><option>A</option><option>B</option><option>tie</option></select></label><label>信心 <select data-field="confidence"><option value="">—</option><option>1</option><option>2</option><option>3</option></select></label></p><label>备注<textarea data-field="comments"></textarea></label>`;root.appendChild(card);}}
function escapeHtml(value){{return value.replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));}}
function formatDuration(value){{return value==null?'—':`${{(value/1000).toFixed(2)}} 秒`;}}
document.getElementById('download').onclick=()=>{{const evaluator=document.getElementById('evaluator').value.trim();const error=document.getElementById('error');if(!evaluator){{error.textContent='请填写评价者 ID';return;}}const rows=[];
for(const card of document.querySelectorAll('[data-id]')){{const row={{evaluator_id:evaluator,trial_id:card.dataset.id}};for(const input of card.querySelectorAll('[data-field]'))row[input.dataset.field]=input.value.trim();for(const metric of metrics)for(const label of ['A','B'])if(!row[`${{metric}}_${{label}}`]){{error.textContent=`${{card.dataset.id}} 的评分未完成`;return;}}if(!['A','B','tie'].includes(row.preference)||!['1','2','3'].includes(row.confidence)){{error.textContent=`${{card.dataset.id}} 的偏好或信心未完成`;return;}}rows.push(row);}}
const quote=v=>`"${{String(v??'').replaceAll('"','""')}}"`;const tsv='\\ufeff'+fields.join('\\t')+'\\n'+rows.map(row=>fields.map(f=>quote(row[f])).join('\\t')).join('\\n')+'\\n';const blob=new Blob([tsv],{{type:'text/tab-separated-values;charset=utf-8'}});const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=`translation-score-${{evaluator}}.tsv`;link.click();URL.revokeObjectURL(link.href);error.textContent='';}};
</script></body></html>"""


def _score(value: str | None, field: str) -> int:
    try:
        parsed = int(value or "")
    except ValueError as exc:
        raise ValueError(f"{field} must be an integer from 1 to 5") from exc
    if not 1 <= parsed <= 5:
        raise ValueError(f"{field} must be an integer from 1 to 5")
    return parsed


def _defects(value: str | None) -> list[str]:
    tags = [tag.strip() for tag in (value or "none").split(",") if tag.strip()]
    unknown = set(tags) - DEFECT_TAGS
    if unknown:
        raise ValueError(f"unknown defect tags: {sorted(unknown)}")
    return tags or ["none"]


def score_translation_evaluation(
    evaluation_dir: Path,
    scorecards: list[Path],
    *,
    minimum_evaluators: int = 3,
) -> dict[str, Any]:
    evaluation_dir = evaluation_dir.expanduser().resolve()
    manifest = json.loads(
        (evaluation_dir / "package/manifest.json").read_text(encoding="utf-8")
    )
    key = json.loads((evaluation_dir / "private_key.json").read_text(encoding="utf-8"))
    trials = {trial["id"]: trial for trial in manifest["trials"]}
    ratings: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for path in scorecards:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
        for row in rows:
            evaluator = (row.get("evaluator_id") or "").strip()
            trial_id = (row.get("trial_id") or "").strip()
            if not evaluator or trial_id not in trials:
                raise ValueError("every row requires a valid evaluator_id and trial_id")
            identity = (evaluator, trial_id)
            if identity in seen:
                raise ValueError(f"duplicate rating row: {evaluator}/{trial_id}")
            seen.add(identity)
            values: dict[str, Any] = {
                "evaluator_id": evaluator,
                "trial_id": trial_id,
                "preference": (row.get("preference") or "").strip(),
                "confidence": int((row.get("confidence") or "3").strip()),
                "comments": (row.get("comments") or "").strip(),
            }
            if values["preference"] not in {"A", "B", "tie"}:
                raise ValueError("preference must be A, B, or tie")
            if values["confidence"] not in {1, 2, 3}:
                raise ValueError("confidence must be an integer from 1 to 3")
            for label in ("A", "B"):
                values[f"defects_{label}"] = _defects(row.get(f"defects_{label}"))
                for metric in METRICS:
                    values[f"{metric}_{label}"] = _score(
                        row.get(f"{metric}_{label}"), f"{metric}_{label}"
                    )
            ratings.append(values)
    evaluator_ids = sorted({rating["evaluator_id"] for rating in ratings})
    expected_trials = set(trials)
    for evaluator in evaluator_ids:
        completed = {
            rating["trial_id"]
            for rating in ratings
            if rating["evaluator_id"] == evaluator
        }
        if completed != expected_trials:
            raise ValueError(f"evaluator {evaluator} must rate every trial")
    decision_ready = len(evaluator_ids) >= minimum_evaluators
    candidate_values: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    trial_values: dict[str, dict[str, dict[str, list[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    language_values: dict[str, dict[str, dict[str, list[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    defects: dict[str, Counter[str]] = defaultdict(Counter)
    preferences: Counter[str] = Counter()
    trial_preference_counts: dict[str, Counter[str]] = defaultdict(Counter)
    for rating in ratings:
        trial_id = rating["trial_id"]
        language = trials[trial_id]["source_language"]
        labels = key["trials"][trial_id]
        if rating["preference"] == "tie":
            preferences["tie"] += 1
            trial_preference_counts[trial_id]["tie"] += 1
        else:
            preferred_candidate = labels[rating["preference"]]
            preferences[preferred_candidate] += 1
            trial_preference_counts[trial_id][preferred_candidate] += 1
        for label in ("A", "B"):
            candidate = labels[label]
            defects[candidate].update(rating[f"defects_{label}"])
            for metric in METRICS:
                score = rating[f"{metric}_{label}"]
                candidate_values[candidate][metric].append(score)
                trial_values[candidate][trial_id][metric].append(score)
                language_values[candidate][language][metric].append(score)
    candidates: dict[str, Any] = {}
    for candidate, values in candidate_values.items():
        metrics = {
            metric: {
                "mean": round(mean(scores), 4),
                "minimum_trial_mean": round(
                    min(mean(trial[metric]) for trial in trial_values[candidate].values()), 4
                ),
            }
            for metric, scores in values.items()
        }
        passed = (
            metrics["adequacy"]["mean"] >= THRESHOLDS["adequacy"]
            and metrics["naturalness"]["mean"] >= THRESHOLDS["naturalness"]
            and metrics["concision"]["mean"] >= THRESHOLDS["concision"]
            and metrics["dubbability"]["mean"] >= THRESHOLDS["dubbability"]
            and metrics["adequacy"]["minimum_trial_mean"]
            >= THRESHOLDS["minimum_trial_adequacy"]
        )
        candidates[candidate] = {
            "decision": "pass" if decision_ready and passed else (
                "fail" if decision_ready else "insufficient_ratings"
            ),
            "metrics": metrics,
            "by_language": {
                language: {
                    metric: round(mean(scores), 4)
                    for metric, scores in language_metrics.items()
                }
                for language, language_metrics in language_values[candidate].items()
            },
            "defects": dict(defects[candidate]),
        }
    trial_agreements: list[float] = []
    for counts in trial_preference_counts.values():
        total = sum(counts.values())
        pair_count = total * (total - 1) / 2
        if pair_count:
            agreeing_pairs = sum(count * (count - 1) / 2 for count in counts.values())
            trial_agreements.append(agreeing_pairs / pair_count)
    return {
        "schema_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "decision_ready": decision_ready,
        "minimum_evaluators": minimum_evaluators,
        "evaluator_count": len(evaluator_ids),
        "evaluators": evaluator_ids,
        "trial_count": len(trials),
        "rating_row_count": len(ratings),
        "thresholds": THRESHOLDS,
        "candidates": candidates,
        "preferences": dict(preferences),
        "preference_pairwise_agreement": round(mean(trial_agreements), 4)
        if trial_agreements
        else None,
        "mean_confidence": round(mean(rating["confidence"] for rating in ratings), 4)
        if ratings
        else None,
        "human_translation_approval_still_required": True,
    }


def write_translation_evaluation_report(
    evaluation_dir: Path, report: dict[str, Any]
) -> tuple[Path, Path]:
    result_path = evaluation_dir / "results.json"
    markdown_path = evaluation_dir / "results.md"
    atomic_write_json(result_path, report)
    lines = [
        "# LinguaDub 翻译盲评结果",
        "",
        f"- 决策就绪：{'是' if report['decision_ready'] else '否'}",
        f"- 评价者：{report['evaluator_count']} / 最少 {report['minimum_evaluators']}",
        f"- 试验数：{report['trial_count']}",
        "- 具体任务译文仍须人工批准：是",
        "",
        "## 候选结果",
        "",
        "| 候选 | 决策 | 准确度 | 自然度 | 简洁度 | 可配音性 | 最低逐句准确度 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for candidate, data in sorted(report["candidates"].items()):
        metrics = data["metrics"]
        lines.append(
            f"| {candidate} | {data['decision']} | {metrics['adequacy']['mean']:.2f} | "
            f"{metrics['naturalness']['mean']:.2f} | {metrics['concision']['mean']:.2f} | "
            f"{metrics['dubbability']['mean']:.2f} | "
            f"{metrics['adequacy']['minimum_trial_mean']:.2f} |"
        )
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return result_path, markdown_path
