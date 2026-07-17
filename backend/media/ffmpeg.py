"""
Pure ffmpeg command builders and binary-path resolution.

Every builder here is a **pure function**: it takes explicit arguments and
returns the argument vector (``list[str]``) for a subprocess call. No process
is spawned and no filesystem side effect occurs. This keeps the exact ffmpeg
invocations in one place so they can be snapshot-tested and reused, while
callers remain responsible for actually running the command (via
``media.runner`` or ``subprocess``).

The command shapes intentionally mirror, byte-for-byte, the commands that were
previously inlined in ``services/optimize_service.py``, ``utils/video.py`` and
``routers/movies.py`` so behaviour is unchanged.
"""

from __future__ import annotations

from typing import List

from backend.utils.ffmpeg_runtime import resolve_binary_path

# Transcode variants accepted by :func:`build_transcode_cmd`.
TRANSCODE_NVENC_CUDA = "nvenc_cuda"
TRANSCODE_NVENC = "nvenc"
TRANSCODE_X264 = "x264"

# Downscale filter expressions (kept identical to the historical commands).
_SCALE_CUDA = (
    "scale_cuda=w='min(1920,iw)':h='min(1080,ih)':"
    "force_original_aspect_ratio=decrease:format=nv12"
)
_SCALE_CPU = "scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease"


# ---------------------------------------------------------------------------
# Binary resolution
# ---------------------------------------------------------------------------

def resolve_binary(env_var: str, default_name: str) -> str:
    """Resolve an ffmpeg-family binary path (env override → PATH → bundle)."""
    return resolve_binary_path(env_var, default_name)


def resolve_ffmpeg() -> str:
    """Resolve the ffmpeg executable path."""
    return resolve_binary("FFMPEG_BIN", "ffmpeg")


def resolve_ffprobe() -> str:
    """Resolve the ffprobe executable path."""
    return resolve_binary("FFPROBE_BIN", "ffprobe")


# ---------------------------------------------------------------------------
# Faststart remux
# ---------------------------------------------------------------------------

def build_faststart_remux_cmd(
    ffmpeg_bin: str,
    in_path: str,
    out_path: str,
    *,
    source_is_mp4: bool = True,
    encoder: str = "libx264",
) -> List[str]:
    """Build a faststart remux command.

    When ``source_is_mp4`` the stream is copied (``-c copy``) and only the
    ``moov`` atom is relocated. Non-MP4 sources are transcoded into an MP4
    container; ``encoder`` selects ``libx264`` (default) or ``h264_nvenc``
    (used as the fallback when libx264 is unavailable). ``in_path`` may be
    ``"pipe:0"`` for the in-memory remux path.
    """
    head = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]
    if source_is_mp4:
        return head + ["-i", in_path, "-c", "copy", "-movflags", "+faststart", out_path]

    if encoder == "libx264":
        video_args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    elif encoder == "h264_nvenc":
        video_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p"]
    else:
        raise ValueError(f"unsupported faststart encoder: {encoder!r}")

    return (
        head
        + ["-fflags", "+genpts", "-i", in_path, "-map", "0"]
        + video_args
        + ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_path]
    )


# ---------------------------------------------------------------------------
# Transcode (downscale to <=1080p h264 + aac + faststart)
# ---------------------------------------------------------------------------

def build_transcode_cmd(
    ffmpeg_bin: str,
    in_path: str,
    out_path: str,
    variant: str,
) -> List[str]:
    """Build an optimise-transcode command for the given ``variant``.

    Variants (see design D8):

    * ``nvenc_cuda`` — full-GPU path (NVDEC decode + scale_cuda + NVENC).
    * ``nvenc``      — CPU decode + NVENC encode (CUDA decode unavailable).
    * ``x264``       — CPU-only libx264 fallback.
    """
    head = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]
    tail = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_path]

    if variant == TRANSCODE_NVENC_CUDA:
        return (
            head
            + ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-i", in_path]
            + ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-vf", _SCALE_CUDA]
            + tail
        )
    if variant == TRANSCODE_NVENC:
        return (
            head
            + ["-i", in_path, "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]
            + ["-vf", _SCALE_CPU, "-pix_fmt", "yuv420p"]
            + tail
        )
    if variant == TRANSCODE_X264:
        return (
            head
            + ["-i", in_path, "-c:v", "libx264", "-preset", "medium", "-crf", "22"]
            + ["-vf", _SCALE_CPU, "-pix_fmt", "yuv420p"]
            + tail
        )
    raise ValueError(f"unsupported transcode variant: {variant!r}")


# ---------------------------------------------------------------------------
# Single-frame extraction (thumbnail contact-sheet tile / hover preview)
# ---------------------------------------------------------------------------

def build_thumbnail_frame_cmd(
    ffmpeg_bin: str,
    in_path: str,
    out_path: str,
    timestamp: float,
) -> List[str]:
    """Extract a single high-quality JPEG frame at ``timestamp`` to a file."""
    return [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-ss", str(timestamp), "-i", in_path,
        "-frames:v", "1", "-q:v", "2", "-y", out_path,
    ]


def build_preview_frame_cmd(
    ffmpeg_bin: str,
    in_path: str,
    timestamp: float,
    width: int,
) -> List[str]:
    """Extract a single scaled MJPEG frame to stdout (hover preview endpoint)."""
    return [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-ss", f"{timestamp:.3f}", "-i", in_path,
        "-frames:v", "1", "-vf", f"scale={int(width)}:-1",
        "-q:v", "8", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
    ]
