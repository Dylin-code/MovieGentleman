"""
Media probing: a single ffprobe call describing a file.

``probe_media`` runs ffprobe **once** (``-show_streams -show_format``) and folds
the result into a :class:`MediaInfo` dataclass covering the first video stream,
the first audio stream and the container. Faststart / fragmented state for MP4
files is derived from :mod:`backend.utils.mp4_atoms` (the same helpers the
router endpoints use), so there is a single source of truth for "is this MP4
streamable".

Unlike :func:`backend.media.integrity.probe_video_info` (video-only dict,
consumed by the optimisation/validation path) this layer also captures the
audio codec, which the browser-compatibility policy needs.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Any, Dict, Optional

from backend.media.ffmpeg import resolve_ffprobe
from backend.utils.mp4_atoms import is_probably_faststart_mp4, mp4_top_level_atom_summary


@dataclass
class MediaInfo:
    """Structured description of a media file.

    Attributes mirror the fields the pipeline/policy layers reason about.
    ``acodec`` is ``None`` when the file has no audio stream. ``is_faststart``
    and ``is_fragmented`` are only meaningful for MP4 files and default to
    ``False`` otherwise. ``ext`` is the lowercased file extension (with dot);
    the rest of the codebase keys MP4-ness off the extension, and ffprobe's
    ``format_name`` cannot distinguish .mp4 from .mov ("mov,mp4,m4a,3gp,...").
    """

    container: str
    vcodec: str
    profile: str
    pix_fmt: str
    width: Optional[int]
    height: Optional[int]
    bitrate: int
    duration: Optional[float]
    acodec: Optional[str]
    is_faststart: bool
    is_fragmented: bool
    ext: str = ""


def run_ffprobe(path: str, ffprobe_bin: str) -> Dict[str, Any]:
    """Run ffprobe and return the parsed JSON payload (streams + format).

    Raises :class:`RuntimeError` if ffprobe exits non-zero. This is the single
    shared ffprobe invocation used by :func:`probe_media` and the router
    ``diagnose`` endpoint.
    """
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        path,
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or b"").decode(errors="ignore")[:300])
    return json.loads(result.stdout.decode("utf-8") or "{}")


def first_video_stream(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Return the first ``codec_type == "video"`` stream, or ``{}``."""
    for stream in payload.get("streams") or []:
        if stream.get("codec_type") == "video":
            return stream
    return {}


def first_audio_stream(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Return the first ``codec_type == "audio"`` stream, or ``{}``."""
    for stream in payload.get("streams") or []:
        if stream.get("codec_type") == "audio":
            return stream
    return {}


def _parse_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mp4_faststart_state(path: str) -> tuple[bool, bool]:
    """Return ``(is_faststart, is_fragmented)`` for an MP4 path."""
    summary = mp4_top_level_atom_summary(path)
    is_fragmented = bool(summary.get("is_fragmented"))
    is_faststart = is_probably_faststart_mp4(path)
    return is_faststart, is_fragmented


def media_info_from_payload(payload: Dict[str, Any], path: str) -> MediaInfo:
    """Fold a raw ffprobe payload into a :class:`MediaInfo`.

    Faststart/fragmented state is read from the file at ``path`` (MP4 only).
    Kept separate from :func:`run_ffprobe` so it can be unit-tested with a
    hand-built payload and no subprocess.
    """
    vstream = first_video_stream(payload)
    astream = first_audio_stream(payload)
    fmt = payload.get("format") or {}

    acodec_raw = astream.get("codec_name")
    acodec = acodec_raw.lower() if acodec_raw else None

    ext = os.path.splitext(path)[1].lower()
    is_faststart = False
    is_fragmented = False
    if ext == ".mp4":
        is_faststart, is_fragmented = _mp4_faststart_state(path)

    return MediaInfo(
        container=fmt.get("format_name") or "",
        vcodec=(vstream.get("codec_name") or "").lower(),
        profile=(vstream.get("profile") or "").lower(),
        pix_fmt=(vstream.get("pix_fmt") or "").lower(),
        width=vstream.get("width"),
        height=vstream.get("height"),
        bitrate=int(vstream.get("bit_rate") or fmt.get("bit_rate") or 0),
        duration=_parse_float(fmt.get("duration")),
        acodec=acodec,
        is_faststart=is_faststart,
        is_fragmented=is_fragmented,
        ext=ext,
    )


def probe_media(path: str, ffprobe_bin: Optional[str] = None) -> MediaInfo:
    """Probe ``path`` with a single ffprobe call and return :class:`MediaInfo`.

    ``ffprobe_bin`` is resolved via :func:`backend.media.ffmpeg.resolve_ffprobe`
    when not supplied.
    """
    resolved = ffprobe_bin or resolve_ffprobe()
    payload = run_ffprobe(path, resolved)
    return media_info_from_payload(payload, path)
