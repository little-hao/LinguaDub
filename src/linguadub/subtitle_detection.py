from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from linguadub.media import duration_seconds


def parse_pgm(data: bytes) -> tuple[int, int, bytes]:
    match = re.match(rb"P5\s+(\d+)\s+(\d+)\s+(\d+)\s", data)
    if not match:
        raise ValueError("invalid PGM frame")
    width, height, maximum = map(int, match.groups())
    if maximum != 255:
        raise ValueError("unsupported PGM depth")
    pixels = data[match.end() :]
    if len(pixels) != width * height:
        raise ValueError("PGM pixel count mismatch")
    return width, height, pixels


def edge_density(width: int, height: int, pixels: bytes, threshold: int = 45) -> float:
    if width < 2 or height < 2:
        return 0.0
    edges = 0
    comparisons = (width - 1) * (height - 1) * 2
    for y in range(height - 1):
        row = y * width
        next_row = (y + 1) * width
        for x in range(width - 1):
            value = pixels[row + x]
            if abs(value - pixels[row + x + 1]) >= threshold:
                edges += 1
            if abs(value - pixels[next_row + x]) >= threshold:
                edges += 1
    return edges / comparisons


def _sample_bottom_band(ffmpeg: str, video: Path, timestamp: float) -> float:
    command = [
        ffmpeg,
        "-v",
        "error",
        "-ss",
        f"{timestamp:.3f}",
        "-i",
        str(video),
        "-vf",
        "crop=iw:ih*0.32:0:ih*0.68,scale=320:-1,format=gray",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "pgm",
        "-",
    ]
    result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
    return edge_density(*parse_pgm(result.stdout))


def detect_existing_subtitles(
    ffmpeg: str, ffprobe: str, video: Path, media: dict[str, Any]
) -> dict[str, Any]:
    duration = duration_seconds(ffprobe, video)
    sample_points = (0.15, 0.35, 0.55, 0.75, 0.90)
    densities = [_sample_bottom_band(ffmpeg, video, duration * point) for point in sample_points]
    subtitle_streams = [
        stream.get("index")
        for stream in media.get("streams", [])
        if stream.get("codec_type") == "subtitle"
    ]
    threshold = 0.018
    text_like_frames = sum(density >= threshold for density in densities)
    hard_subtitle_suspected = text_like_frames >= 2
    detected = bool(subtitle_streams) or hard_subtitle_suspected
    return {
        "detected": detected,
        "subtitle_streams": subtitle_streams,
        "hard_subtitle_suspected": hard_subtitle_suspected,
        "sample_edge_densities": [round(value, 6) for value in densities],
        "edge_threshold": threshold,
        "recommended_margin_v": 108 if detected else 24,
        "confidence": "heuristic" if hard_subtitle_suspected else "track" if subtitle_streams else "none",
    }

