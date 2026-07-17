"""
Single-process multi-frame extraction (design D9).

Historically the contact-sheet thumbnail spawned one ffmpeg per tile (20
processes, each open+seek+decode) and pasted the tiles with PIL, and CLIP
sampling spawned one ffmpeg per frame. The builders here produce a **single**
ffmpeg invocation that decodes the source once and emits either:

* a tiled contact sheet (``fps`` + ``scale`` + ``tile`` filters, one JPEG), or
* a numbered frame series (``fps`` + ``scale``, ``frame_%03d.jpg``).

Like ``media.ffmpeg``, every builder is a pure function returning the argument
vector; no process is spawned here except by the explicit execution helper
:func:`run_with_software_fallback`, which tries ``-hwaccel auto`` first and
retries with software decoding on a non-zero exit (D9: hardware decode is an
opportunistic speed-up, never a correctness requirement).

This module is intentionally separate from ``media.ffmpeg`` (whose commands
are byte-for-byte historical snapshots) so the new D9 command shapes evolve
independently.
"""

from __future__ import annotations

import logging
from subprocess import CompletedProcess
from typing import Callable, List

from backend.media.runner import run_command

logger = logging.getLogger("moviegentleman.media.frames")

# Minimum fps expression value; avoids emitting "0.000000" for absurdly long
# durations, which the fps filter would reject.
_MIN_FPS = 1e-6


def _fps_value(count: int, duration: float) -> str:
    """Sampling rate that spreads ``count`` frames evenly over ``duration``."""
    return f"{max(count / duration, _MIN_FPS):.6f}"


def build_contact_sheet_cmd(
    ffmpeg_bin: str,
    in_path: str,
    out_path: str,
    duration: float,
    *,
    frames: int = 20,
    cols: int = 5,
    rows: int = 4,
    tile_width: int = 320,
    hwaccel: bool = False,
    keyframes_only: bool = False,
) -> List[str]:
    """Build a one-shot contact-sheet command (single decode, single JPEG).

    Samples ``frames`` frames evenly across ``duration``, scales each tile to
    ``tile_width`` (height auto, kept even for the MJPEG encoder) and tiles
    them into a ``cols`` x ``rows`` grid. ``-frames:v 1`` emits exactly one
    sheet; when the source yields fewer frames than the grid holds (e.g.
    sub-second clips) the ``tile`` filter flushes a partial sheet at EOF,
    padding unused cells with black — matching the old PIL black canvas.

    ``keyframes_only`` adds ``-skip_frame nokey`` so the decoder touches only
    keyframes instead of every frame. The ``fps`` filter drops frames *after*
    decoding, so on long files a plain single pass decodes the entire stream;
    keyframe-only decoding restores the old seek-based cost profile while
    keeping the single process. Only appropriate when the sampling interval is
    much coarser than the source GOP length (callers gate on interval).
    """
    if duration <= 0:
        raise ValueError(f"duration must be positive, got {duration!r}")
    if frames <= 0 or cols <= 0 or rows <= 0 or tile_width <= 0:
        raise ValueError("frames/cols/rows/tile_width must all be positive")

    vf = f"fps={_fps_value(frames, duration)},scale={tile_width}:-2,tile={cols}x{rows}"
    head = [ffmpeg_bin, "-hide_banner", "-loglevel", "error"]
    if hwaccel:
        head += ["-hwaccel", "auto"]
    if keyframes_only:
        head += ["-skip_frame", "nokey"]
    return head + ["-i", in_path, "-vf", vf, "-frames:v", "1", "-q:v", "2", "-y", out_path]


def build_frame_series_cmd(
    ffmpeg_bin: str,
    in_path: str,
    out_pattern: str,
    duration: float,
    *,
    count: int = 30,
    max_side: int = 512,
    hwaccel: bool = False,
    keyframes_only: bool = False,
) -> List[str]:
    """Build a one-shot frame-series command (single decode, N numbered JPEGs).

    ``out_pattern`` is an image2 pattern such as ``.../frame_%03d.jpg``. The
    input is pre-seeked to the midpoint of the first segment so the sampled
    instants match the historical per-timestamp extraction
    (``duration * (i + 0.5) / count``). ``-frames:v count`` caps the output;
    very short clips may legitimately yield fewer frames.

    ``keyframes_only`` decodes keyframes only (see
    :func:`build_contact_sheet_cmd`) — use when ``duration / count`` is much
    larger than the source GOP so long files avoid a full decode.
    """
    if duration <= 0:
        raise ValueError(f"duration must be positive, got {duration!r}")
    if count <= 0 or max_side <= 0:
        raise ValueError("count/max_side must be positive")

    start = duration * 0.5 / count
    vf = f"fps={_fps_value(count, duration)},scale='min({max_side},iw)':-1"
    head = [ffmpeg_bin, "-hide_banner", "-loglevel", "error"]
    if hwaccel:
        head += ["-hwaccel", "auto"]
    if keyframes_only:
        head += ["-skip_frame", "nokey"]
    return head + [
        "-ss", f"{start:.6f}", "-i", in_path,
        "-vf", vf, "-frames:v", str(count), "-q:v", "2", "-y", out_pattern,
    ]


def build_timestamp_frame_cmd(
    ffmpeg_bin: str,
    in_path: str,
    out_path: str,
    timestamp: float,
    max_side: int = 512,
) -> List[str]:
    """Extract a single scaled JPEG at an explicit ``timestamp``.

    Kept for the explicit-timestamps sampling path (e.g. actress face
    re-sampling asks for specific instants); the command mirrors the historical
    inline command in ``utils.video.sample_video_frames`` byte-for-byte.
    """
    return [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-ss", str(timestamp), "-i", in_path,
        "-frames:v", "1", "-q:v", "2",
        "-vf", f"scale='min({max_side},iw)':-1", "-y", out_path,
    ]


def run_with_software_fallback(
    build_cmd: Callable[[bool], List[str]],
) -> "CompletedProcess[bytes]":
    """Run the hwaccel variant of a command; retry with software decode on failure.

    ``build_cmd`` receives ``hwaccel`` (bool) and returns the argument vector —
    pass a lambda closing over the other builder arguments. The hardware
    attempt (``-hwaccel auto``) runs first; any non-zero exit triggers exactly
    one software retry (logged at debug level). The final
    :class:`subprocess.CompletedProcess` is returned either way, so only a
    failure of *both* attempts surfaces as a non-zero ``returncode``.
    """
    hw_proc = run_command(build_cmd(True))
    if hw_proc.returncode == 0:
        return hw_proc

    stderr = (hw_proc.stderr or b"").decode("utf-8", errors="replace").strip()
    logger.debug(
        "event=frames.hwaccel_fallback rc=%s err=%s",
        hw_proc.returncode,
        stderr[:500],
    )
    return run_command(build_cmd(False))
