"""Snapshot tests: media.ffmpeg builders must match the historical commands.

The expected argument vectors below are copied verbatim from the commands that
were previously inlined in ``services/optimize_service.py`` (transcode /
faststart remux), ``utils/video.py`` (thumbnail frame) and
``routers/movies.py`` (preview frame). If a builder drifts from the original
command, these tests fail.
"""

import pytest

from backend.media.ffmpeg import (
    build_faststart_remux_cmd,
    build_preview_frame_cmd,
    build_thumbnail_frame_cmd,
    build_transcode_cmd,
)

FF = "ffmpeg.exe"
IN = "input.mkv"
OUT = "output.mp4"

_HEAD = [FF, "-hide_banner", "-loglevel", "error", "-y"]
_SCALE_CPU = "scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease"
_TAIL = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", OUT]


# ---------------------------------------------------------------------------
# Faststart remux
# ---------------------------------------------------------------------------

def test_faststart_remux_mp4_copy():
    assert build_faststart_remux_cmd(FF, IN, OUT) == _HEAD + [
        "-i", IN, "-c", "copy", "-movflags", "+faststart", OUT,
    ]


def test_faststart_remux_from_pipe():
    # In-memory remux: identical command with pipe:0 as the input.
    assert build_faststart_remux_cmd(FF, "pipe:0", OUT) == _HEAD + [
        "-i", "pipe:0", "-c", "copy", "-movflags", "+faststart", OUT,
    ]


def test_faststart_remux_non_mp4_libx264():
    assert build_faststart_remux_cmd(FF, IN, OUT, source_is_mp4=False) == _HEAD + [
        "-fflags", "+genpts", "-i", IN, "-map", "0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", OUT,
    ]


def test_faststart_remux_non_mp4_nvenc_fallback():
    assert build_faststart_remux_cmd(
        FF, IN, OUT, source_is_mp4=False, encoder="h264_nvenc"
    ) == _HEAD + [
        "-fflags", "+genpts", "-i", IN, "-map", "0",
        "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", OUT,
    ]


def test_faststart_remux_rejects_unknown_encoder():
    with pytest.raises(ValueError):
        build_faststart_remux_cmd(FF, IN, OUT, source_is_mp4=False, encoder="av1")


# ---------------------------------------------------------------------------
# Transcode variants
# ---------------------------------------------------------------------------

def test_transcode_nvenc_cuda():
    assert build_transcode_cmd(FF, IN, OUT, "nvenc_cuda") == _HEAD + [
        "-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-i", IN,
        "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23",
        "-vf", "scale_cuda=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:format=nv12",
    ] + _TAIL


def test_transcode_nvenc_cpu_decode():
    assert build_transcode_cmd(FF, IN, OUT, "nvenc") == _HEAD + [
        "-i", IN, "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23",
        "-vf", _SCALE_CPU, "-pix_fmt", "yuv420p",
    ] + _TAIL


def test_transcode_x264():
    assert build_transcode_cmd(FF, IN, OUT, "x264") == _HEAD + [
        "-i", IN, "-c:v", "libx264", "-preset", "medium", "-crf", "22",
        "-vf", _SCALE_CPU, "-pix_fmt", "yuv420p",
    ] + _TAIL


def test_transcode_rejects_unknown_variant():
    with pytest.raises(ValueError):
        build_transcode_cmd(FF, IN, OUT, "bogus")


# ---------------------------------------------------------------------------
# Single-frame extraction
# ---------------------------------------------------------------------------

def test_thumbnail_frame_cmd():
    assert build_thumbnail_frame_cmd(FF, IN, "frame.jpg", 12.5) == [
        FF, "-hide_banner", "-loglevel", "error",
        "-ss", "12.5", "-i", IN,
        "-frames:v", "1", "-q:v", "2", "-y", "frame.jpg",
    ]


def test_preview_frame_cmd():
    assert build_preview_frame_cmd(FF, IN, 3.14159, 160) == [
        FF, "-hide_banner", "-loglevel", "error",
        "-ss", "3.142", "-i", IN,
        "-frames:v", "1", "-vf", "scale=160:-1",
        "-q:v", "8", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
    ]
