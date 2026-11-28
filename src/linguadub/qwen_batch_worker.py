"""Short-lived MLX worker that loads Qwen once for up to three utterances."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

LANGUAGE_ALIASES = {
    "zh": "chinese",
    "zh-cn": "chinese",
    "cmn": "chinese",
    "en": "english",
    "ja": "japanese",
}

CLONE_MODES = {"icl", "speaker_embedding"}
GENERATION_FIELDS = {"temperature", "top_p", "top_k", "repetition_penalty"}


def normalize_language(value: str | None) -> str:
    normalized = (value or "chinese").strip().lower()
    return LANGUAGE_ALIASES.get(normalized, normalized)


def generation_options(value: object) -> dict[str, float | int]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError("generation must be an object")
    unknown = set(value) - GENERATION_FIELDS
    if unknown:
        raise ValueError(f"unsupported generation options: {sorted(unknown)}")

    result: dict[str, float | int] = {}
    for name, raw in value.items():
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise TypeError(f"{name} must be numeric")
        if name == "top_k":
            if not isinstance(raw, int) or raw < 0:
                raise ValueError("top_k must be a non-negative integer")
            result[name] = raw
        elif name == "top_p":
            if not 0 < raw <= 1:
                raise ValueError("top_p must be greater than zero and at most one")
            result[name] = float(raw)
        elif name == "temperature":
            if not 0 <= raw <= 2:
                raise ValueError("temperature must be between zero and two")
            result[name] = float(raw)
        else:
            if raw <= 0:
                raise ValueError("repetition_penalty must be greater than zero")
            result[name] = float(raw)
    return result


def generate_speaker_embedding_audio(
    *,
    model: object,
    text: str,
    ref_audio: str,
    language: str,
    output_dir: Path,
    prefix: str,
    generation: dict[str, float | int],
) -> bool:
    """Use Qwen's x-vector path without MLX Audio auto-transcribing the reference."""
    import numpy as np
    from mlx_audio.audio_io import write as audio_write

    generated = False
    for result_index, result in enumerate(
        model.generate(
            text=text,
            ref_audio=ref_audio,
            ref_text=None,
            lang_code=language,
            verbose=False,
            **generation,
        )
    ):
        if result.audio.size == 0:
            continue
        destination = output_dir / f"{prefix}_{result_index:03d}.wav"
        audio_write(
            str(destination),
            np.array(result.audio),
            result.sample_rate,
            format="wav",
        )
        generated = True
    return generated


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    request_path = Path(args.request)
    request = json.loads(request_path.read_text(encoding="utf-8"))
    items = request["items"]
    language = normalize_language(request.get("language"))
    clone_mode = request.get("clone_mode", "icl")
    if clone_mode not in CLONE_MODES:
        raise ValueError(f"clone_mode must be one of {sorted(CLONE_MODES)}")
    generation = generation_options(request.get("generation"))
    seed = request.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or seed < 0):
        raise ValueError("seed must be a non-negative integer")
    if not 1 <= len(items) <= 3:
        raise ValueError("Qwen batch worker accepts one to three items")

    import mlx.core as mx
    from mlx_audio.tts.generate import generate_audio
    from mlx_audio.tts.utils import load_model

    model = load_model(request["model"])
    outputs: dict[str, str] = {}
    for index, item in enumerate(items):
        if seed is not None:
            mx.random.seed(seed + index)
        output_dir = Path(item["output_dir"])
        output_dir.mkdir(parents=True, exist_ok=True)
        prefix = item["prefix"]
        before = set(output_dir.glob(f"{prefix}*.wav"))
        if clone_mode == "speaker_embedding":
            success = generate_speaker_embedding_audio(
                model=model,
                text=item["text"],
                ref_audio=item["ref_audio"],
                language=language,
                output_dir=output_dir,
                prefix=prefix,
                generation=generation,
            )
        else:
            success = generate_audio(
                model=model,
                text=item["text"],
                ref_audio=item["ref_audio"],
                ref_text=item["ref_text"],
                lang_code=language,
                output_path=str(output_dir),
                file_prefix=prefix,
                audio_format="wav",
                verbose=False,
                **generation,
            )
        if not success:
            raise RuntimeError(f"Qwen generation failed for {item['id']}")
        created = sorted(set(output_dir.glob(f"{prefix}*.wav")) - before)
        if not created:
            created = sorted(output_dir.glob(f"{prefix}*.wav"))
        if not created:
            raise RuntimeError(f"Qwen produced no audio for {item['id']}")
        outputs[item["id"]] = str(created[-1])
    print(
        json.dumps(
            {
                "outputs": outputs,
                "language": language,
                "clone_mode": clone_mode,
                "generation": generation,
                "seed": seed,
                "mlx_peak_memory_bytes": int(mx.get_peak_memory()),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
