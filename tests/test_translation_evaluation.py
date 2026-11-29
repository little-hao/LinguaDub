import csv
import json
import wave
from pathlib import Path

import pytest

from linguadub.translation_evaluation import (
    SCORE_FIELDS,
    _duration_ms,
    create_translation_evaluation,
    score_translation_evaluation,
    write_translation_evaluation_report,
)


def _spec(tmp_path: Path) -> Path:
    source_en = tmp_path / "source-en.wav"
    source_ja = tmp_path / "source-ja.wav"
    local_en = tmp_path / "local-en.wav"
    local_ja = tmp_path / "local-ja.wav"
    baseline_en = tmp_path / "baseline-en.wav"
    baseline_ja = tmp_path / "baseline-ja.wav"
    for path in (
        source_en,
        source_ja,
        local_en,
        local_ja,
        baseline_en,
        baseline_ja,
    ):
        path.write_bytes(path.name.encode())
    spec = {
        "authorization": "synthetic",
        "material_note": "合成双语测试文本",
        "trials": [
            {
                "id": "en-001",
                "source_language": "en",
                "source_text": "The meeting starts now.",
                "source_audio": str(source_en),
                "candidates": {
                    "local-model": {
                        "text": "会议现在开始。",
                        "audio": str(local_en),
                    },
                    "baseline": {
                        "text": "现在会议开始。",
                        "audio": str(baseline_en),
                    },
                },
            },
            {
                "id": "ja-001",
                "source_language": "ja",
                "source_text": "今日はいい天気です。",
                "source_kana": "きょうはいいてんきです。",
                "source_audio": str(source_ja),
                "candidates": {
                    "local-model": {
                        "text": "今天天气很好。",
                        "audio": str(local_ja),
                    },
                    "baseline": {
                        "text": "今日是好天气。",
                        "audio": str(baseline_ja),
                    },
                },
            },
        ],
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return path


def test_create_blind_translation_package(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    manifest_path, key_path, scorecard_path = create_translation_evaluation(
        _spec(tmp_path), output, seed=7
    )

    manifest_text = manifest_path.read_text(encoding="utf-8")
    assert "local-model" not in manifest_text
    assert "baseline" not in manifest_text
    assert "local-model" in key_path.read_text(encoding="utf-8")
    assert scorecard_path.is_file()
    assert "きょうはいいてんきです" in manifest_text
    manifest = json.loads(manifest_text)
    assert manifest["trials"][0]["source_audio"].startswith("audio/")
    assert manifest["trials"][0]["candidates"][0]["audio"].startswith("audio/")
    assert (output / "package" / manifest["trials"][0]["source_audio"]).is_file()
    html = (output / "package/evaluate.html").read_text(encoding="utf-8")
    assert "校验并下载评分表" in html
    assert "<audio controls" in html
    assert "join('\\n')" in html
    assert "local-model" not in html
    assert "private_key.json" in (output / "package/INSTRUCTIONS.txt").read_text()


def test_japanese_trial_requires_kana(tmp_path: Path) -> None:
    spec = json.loads(_spec(tmp_path).read_text(encoding="utf-8"))
    spec["trials"][1]["source_kana"] = "東寺五大明王"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError, match="must contain kana"):
        create_translation_evaluation(path, tmp_path / "evaluation")


def test_material_note_cannot_reveal_candidate_name(tmp_path: Path) -> None:
    spec = json.loads(_spec(tmp_path).read_text(encoding="utf-8"))
    spec["material_note"] = "比较 local-model 与另一候选"
    path = tmp_path / "leaky.json"
    path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError, match="must not reveal candidate names"):
        create_translation_evaluation(path, tmp_path / "evaluation")


def test_duration_reads_normalized_wav_frames(tmp_path: Path) -> None:
    audio = tmp_path / "one-second.wav"
    with wave.open(str(audio), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\0\0" * 24000)

    assert _duration_ms(audio) == 1000


def _completed_scorecard(
    output: Path, destination: Path, evaluators: tuple[str, ...]
) -> Path:
    key = json.loads((output / "private_key.json").read_text(encoding="utf-8"))
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_FIELDS, delimiter="\t")
        writer.writeheader()
        for evaluator in evaluators:
            for trial_id, labels in key["trials"].items():
                preferred = next(
                    label for label, candidate in labels.items() if candidate == "local-model"
                )
                row = {
                    "evaluator_id": evaluator,
                    "trial_id": trial_id,
                    "preference": preferred,
                    "confidence": 3,
                    "defects_A": "none",
                    "defects_B": "grammar",
                }
                for label in ("A", "B"):
                    high = label == preferred
                    for metric in ("adequacy", "naturalness", "concision", "dubbability"):
                        row[f"{metric}_{label}"] = 5 if high else 3
                writer.writerow(row)
    return destination


def test_score_translation_package_with_three_evaluators(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    create_translation_evaluation(_spec(tmp_path), output, seed=11)
    scorecard = _completed_scorecard(
        output, tmp_path / "scores.tsv", ("one", "two", "three")
    )

    report = score_translation_evaluation(output, [scorecard])

    assert report["decision_ready"] is True
    assert report["evaluator_count"] == 3
    assert report["candidates"]["local-model"]["decision"] == "pass"
    assert report["candidates"]["baseline"]["decision"] == "fail"
    assert report["candidates"]["local-model"]["by_language"]["en"]["adequacy"] == 5
    assert report["preference_pairwise_agreement"] == 1
    assert report["human_translation_approval_still_required"] is True
    paths = write_translation_evaluation_report(output, report)
    assert paths[0].is_file()
    assert "翻译盲评结果" in paths[1].read_text(encoding="utf-8")


def test_score_requires_complete_evaluator(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    create_translation_evaluation(_spec(tmp_path), output, seed=11)
    full = _completed_scorecard(output, tmp_path / "full.tsv", ("one",))
    rows = list(csv.DictReader(full.open(encoding="utf-8"), delimiter="\t"))
    with full.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_FIELDS, delimiter="\t")
        writer.writeheader()
        writer.writerow(rows[0])

    with pytest.raises(ValueError, match="must rate every trial"):
        score_translation_evaluation(output, [full])


def test_score_rejects_unknown_defect(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    create_translation_evaluation(_spec(tmp_path), output, seed=11)
    scorecard = _completed_scorecard(output, tmp_path / "scores.tsv", ("one",))
    rows = list(csv.DictReader(scorecard.open(encoding="utf-8"), delimiter="\t"))
    rows[0]["defects_A"] = "hallucination"
    with scorecard.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_FIELDS, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(ValueError, match="unknown defect tags"):
        score_translation_evaluation(output, [scorecard])
