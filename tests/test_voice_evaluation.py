import csv
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from linguadub.voice_evaluation import (
    SCORE_FIELDS,
    _prepare_audio,
    create_voice_evaluation,
    score_voice_evaluation,
    write_voice_evaluation_report,
)


def test_prepare_audio_uses_measured_two_pass_loudnorm(tmp_path: Path, monkeypatch) -> None:
    calls = []

    def fake_run(command, *, log_path):
        calls.append((command, log_path))
        return SimpleNamespace(
            stderr='''{
                "input_i": "-24.42",
                "input_tp": "-5.83",
                "input_lra": "2.00",
                "input_thresh": "-35.21",
                "target_offset": "0.01"
            }'''
        )

    monkeypatch.setattr("linguadub.voice_evaluation.run_process", fake_run)
    _prepare_audio(
        tmp_path / "source.wav",
        tmp_path / "target.wav",
        ffmpeg="ffmpeg",
        log_path=tmp_path / "normalize.log",
        integrated_lufs=-22,
    )

    assert len(calls) == 2
    assert any(
        "loudnorm=I=-22:TP=-2:LRA=7:print_format=json" in argument
        for argument in calls[0][0]
    )
    applied_filter = calls[1][0][calls[1][0].index("-af") + 1]
    assert applied_filter.startswith("loudnorm=I=-22:TP=-2:LRA=7")
    assert "linear=true" in applied_filter
    assert "measured_I=-24.42" in applied_filter
    assert calls[0][1].name == "normalize_measure.log"


def _spec(tmp_path: Path) -> Path:
    reference = tmp_path / "reference.wav"
    reference.write_bytes(b"reference")
    trials = []
    for index in range(2):
        qwen = tmp_path / f"qwen-{index}.wav"
        system = tmp_path / f"system-{index}.wav"
        qwen.write_bytes(f"qwen-{index}".encode())
        system.write_bytes(f"system-{index}".encode())
        trials.append(
            {
                "id": f"trial-{index}",
                "text": "测试文本",
                "candidates": {"qwen": str(qwen), "system": str(system)},
            }
        )
    path = tmp_path / "spec.json"
    path.write_text(
        json.dumps(
            {
                "authorization": "synthetic",
                "reference_audio": str(reference),
                "reference_language": "en",
                "reference_text": "This is a synthetic reference.",
                "target_language": "zh-CN",
                "trials": trials,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_create_blind_package_hides_backend_names(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    manifest_path, key_path, scorecard_path = create_voice_evaluation(
        _spec(tmp_path), output, seed=7
    )
    manifest_text = manifest_path.read_text(encoding="utf-8")
    assert "qwen" not in manifest_text
    assert "system" not in manifest_text
    assert "qwen" in key_path.read_text(encoding="utf-8")
    assert scorecard_path.is_file()
    manifest = json.loads(manifest_text)
    assert manifest["schema_version"] == 2
    assert manifest["audio_normalization"]["enabled"] is False
    assert manifest["rubric"]["similarity"]["5"].startswith("Highly convincing")
    assert manifest["reference_language"] == "en"
    assert manifest["reference_text"] == "This is a synthetic reference."
    instructions = (output / "package" / "INSTRUCTIONS.txt").read_text()
    assert "必须分开判断" in instructions
    assert "timbre_drift" in instructions
    evaluator_html = (output / "package" / "evaluate.html").read_text()
    assert "校验并下载评分表" in evaluator_html
    assert "trial-0" in evaluator_html
    assert "This is a synthetic reference." in evaluator_html
    assert "qwen" not in evaluator_html
    assert "system" not in evaluator_html


def test_japanese_reference_text_requires_kana(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    data = json.loads(spec.read_text(encoding="utf-8"))
    data["reference_language"] = "ja"
    data["reference_text"] = "東寺五大明王"
    spec.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="must contain kana"):
        create_voice_evaluation(spec, tmp_path / "evaluation", seed=7)


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (True, TypeError),
        ("-22", TypeError),
        (-41, ValueError),
        (-9, ValueError),
        (float("nan"), ValueError),
    ],
)
def test_normalization_lufs_must_be_finite_and_in_range(
    tmp_path: Path, value, error
) -> None:
    spec = _spec(tmp_path)
    data = json.loads(spec.read_text(encoding="utf-8"))
    data["normalization_lufs"] = value
    spec.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(error, match="normalization_lufs"):
        create_voice_evaluation(spec, tmp_path / "evaluation", seed=7)


def test_score_blind_evaluation_with_three_evaluators(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    create_voice_evaluation(_spec(tmp_path), output, seed=11)
    key = json.loads((output / "private_key.json").read_text(encoding="utf-8"))
    scorecard = tmp_path / "completed.tsv"
    with scorecard.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_FIELDS, delimiter="\t")
        writer.writeheader()
        for evaluator in ("one", "two", "three"):
            for trial_id, labels in key["trials"].items():
                qwen_label = next(
                    label for label, value in labels.items() if value["backend"] == "qwen"
                )
                values = {
                    "evaluator_id": evaluator,
                    "trial_id": trial_id,
                    "preference": qwen_label,
                }
                for label in ("A", "B"):
                    high = label == qwen_label
                    values.update(
                        {
                            f"similarity_{label}": 5 if high else 2,
                            f"naturalness_{label}": 4 if high else 3,
                            f"intelligibility_{label}": 5 if high else 3,
                        }
                    )
                writer.writerow(values)
    report = score_voice_evaluation(output, [scorecard])
    assert report["decision_ready"] is True
    assert report["all_evaluators_complete"] is True
    assert report["expected_rating_rows"] == 6
    assert report["candidates"]["qwen"]["decision"] == "pass"
    assert report["candidates"]["system"]["decision"] == "fail"
    assert report["candidates"]["qwen"]["metrics"]["similarity"][
        "minimum_trial_mean"
    ] == 5
    assert report["pairwise"]["metrics"]["similarity"][
        "mean_delta_first_minus_second"
    ] in {-3, 3}
    assert report["evaluation_quality"]["mean_confidence"] == 3
    result_path = write_voice_evaluation_report(output, report)
    assert result_path.name == "results.json"
    markdown = result_path.with_suffix(".md").read_text(encoding="utf-8")
    assert "# LinguaDub 音色盲评结果" in markdown
    assert "候选结果" in markdown
    insufficient = score_voice_evaluation(output, [scorecard], minimum_evaluators=4)
    assert insufficient["decision_ready"] is False
    assert insufficient["candidates"]["qwen"]["decision"] == "insufficient_ratings"


def test_score_requires_every_evaluator_to_complete_all_trials(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    create_voice_evaluation(_spec(tmp_path), output, seed=11)
    scorecard = tmp_path / "incomplete.tsv"
    with scorecard.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_FIELDS, delimiter="\t")
        writer.writeheader()
        writer.writerow(
            {
                "evaluator_id": "one",
                "trial_id": "trial-0",
                "similarity_A": 4,
                "naturalness_A": 4,
                "intelligibility_A": 5,
                "similarity_B": 3,
                "naturalness_B": 3,
                "intelligibility_B": 4,
                "preference": "A",
            }
        )
    with pytest.raises(ValueError, match="must rate every trial"):
        score_voice_evaluation(output, [scorecard])


def test_score_validates_defect_tags(tmp_path: Path) -> None:
    output = tmp_path / "evaluation"
    create_voice_evaluation(_spec(tmp_path), output, seed=11)
    scorecard = tmp_path / "bad-defect.tsv"
    with scorecard.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORE_FIELDS, delimiter="\t")
        writer.writeheader()
        for trial_id in ("trial-0", "trial-1"):
            writer.writerow(
                {
                    "evaluator_id": "one",
                    "trial_id": trial_id,
                    "similarity_A": 4,
                    "naturalness_A": 4,
                    "intelligibility_A": 5,
                    "similarity_B": 3,
                    "naturalness_B": 3,
                    "intelligibility_B": 4,
                    "preference": "A",
                    "defects_A": "unknown_artifact",
                }
            )
    with pytest.raises(ValueError, match="unknown defect tags"):
        score_voice_evaluation(output, [scorecard])
