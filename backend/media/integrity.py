"""
Validation helpers for generated video files.

Migrated verbatim from ``backend/services/video_integrity.py`` (design D12 —
the "validate output before overwriting the original" safety mechanism must be
preserved). ``services/video_integrity.py`` is retained as a thin re-export so
existing imports keep working.

``probe_video_info`` here returns a plain ``dict`` describing only the first
video stream. It is deliberately kept distinct from ``media.probe.MediaInfo``
(which additionally captures the audio stream and container faststart state):
this dict shape is what the optimisation/validation code already consumes, so
it stays byte-compatible with the previous behaviour.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Dict, Optional, Tuple


def parse_positive_float(value: Any) -> Optional[float]:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed <= 0:
        return None
    return parsed


def probe_video_info(path: str, ffprobe_bin: str) -> Dict[str, Any]:
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=codec_name,profile,pix_fmt,width,height,bit_rate,avg_frame_rate",
        "-show_entries",
        "format=duration,bit_rate,format_name",
        "-of",
        "json",
        path,
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or b"").decode(errors="ignore")[:300])

    payload = json.loads(result.stdout.decode("utf-8") or "{}")
    streams = payload.get("streams") or []
    stream = streams[0] if streams else {}
    fmt = payload.get("format") or {}
    return {
        "has_video": bool(stream),
        "codec": (stream.get("codec_name") or "").lower(),
        "profile": (stream.get("profile") or "").lower(),
        "pix_fmt": (stream.get("pix_fmt") or "").lower(),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "avg_fps": stream.get("avg_frame_rate"),
        "duration": fmt.get("duration"),
        "bitrate": int(stream.get("bit_rate") or fmt.get("bit_rate") or 0),
        "format": fmt.get("format_name") or "",
    }


def validate_video_output(
    path: str,
    ffprobe_bin: str,
    source_info: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    if not os.path.exists(path):
        return False, "output file was not created"
    if os.path.getsize(path) <= 0:
        return False, "output file is empty"

    try:
        output_info = probe_video_info(path, ffprobe_bin)
    except Exception as exc:
        return False, f"ffprobe failed on output: {exc}"

    if not output_info.get("has_video"):
        return False, "output has no video stream"
    if not output_info.get("codec"):
        return False, "output video codec is missing"
    if not output_info.get("width") or not output_info.get("height"):
        return False, "output video dimensions are missing"

    source_duration = parse_positive_float((source_info or {}).get("duration"))
    output_duration = parse_positive_float(output_info.get("duration"))
    if source_duration is not None:
        if output_duration is None:
            return False, "output duration is missing"
        if source_duration > 5 and output_duration < source_duration * 0.95:
            return False, (
                f"output duration is too short "
                f"({output_duration:.2f}s < {source_duration:.2f}s)"
            )

    return True, ""
