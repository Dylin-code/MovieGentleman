import glob
import logging
import os
import shutil
import subprocess
import tempfile
from typing import List, Optional

from PIL import Image

from backend.media import frames as media_frames
from backend.media.ffmpeg import resolve_binary

logger = logging.getLogger("moviegentleman.video")

FRAME_COUNT = 20
GRID_COLS = 5
GRID_ROWS = 4
THUMBNAIL_TILE_WIDTH = 320

# When the sampling interval (duration / frame count) is at least this many
# seconds, decode keyframes only (-skip_frame nokey): keyframes are then dense
# relative to the sampling grid, so tiles stay distinct while long files avoid
# a full decode (the fps filter drops frames only AFTER decoding).
KEYFRAME_ONLY_MIN_INTERVAL = 10.0


def _resolve_binary(env_var: str, default_name: str) -> str:
    """Resolve an ffmpeg-family binary; re-exports the media-layer resolver."""
    return resolve_binary(env_var, default_name)


def get_video_duration(video_path: str) -> float:
    """Return the duration of a video in seconds using ffprobe."""
    try:
        ffprobe_bin = _resolve_binary("FFPROBE_BIN", "ffprobe")
    except FileNotFoundError as e:
        logger.warning("event=ffprobe.missing detail=%s", str(e))
        return 0.0

    try:
        result = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                video_path,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        return float(result.stdout.strip())
    except Exception as e:
        logger.warning("event=ffprobe.error path=%s err=%s", video_path, str(e))
        return 0.0


def generate_thumbnail(video_path: str, output_path: str) -> bool:
    """
    Generate a 5x4 contact sheet thumbnail for the given video.

    Single ffmpeg process (D9): fps+scale+tile filters decode the source once
    and emit the tiled JPEG directly — no per-tile spawns, no PIL pasting.
    Hardware decode is attempted first and falls back to software on failure.
    Returns True if successful (output file produced), False otherwise.
    """
    try:
        try:
            ffmpeg_bin = _resolve_binary("FFMPEG_BIN", "ffmpeg")
        except FileNotFoundError as e:
            logger.warning("event=ffmpeg.missing detail=%s", str(e))
            return False

        duration = get_video_duration(video_path)
        if duration <= 0:
            return False

        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

        def _run_sheet(keyframes_only: bool):
            return media_frames.run_with_software_fallback(
                lambda hw: media_frames.build_contact_sheet_cmd(
                    ffmpeg_bin,
                    video_path,
                    output_path,
                    duration,
                    frames=FRAME_COUNT,
                    cols=GRID_COLS,
                    rows=GRID_ROWS,
                    tile_width=THUMBNAIL_TILE_WIDTH,
                    hwaccel=hw,
                    keyframes_only=keyframes_only,
                )
            )

        keyframes_only = (duration / FRAME_COUNT) >= KEYFRAME_ONLY_MIN_INTERVAL
        proc = _run_sheet(keyframes_only)
        if keyframes_only and (proc.returncode != 0 or not os.path.exists(output_path)):
            # Pathological keyframe placement (e.g. a single keyframe) can
            # starve the tile filter — fall back to a full decode once.
            logger.debug("event=thumbnail.keyframe_only_retry_full path=%s", video_path)
            proc = _run_sheet(False)
        if proc.returncode != 0 or not os.path.exists(output_path):
            stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            logger.warning(
                "event=thumbnail.ffmpeg_failed path=%s rc=%s err=%s",
                video_path,
                proc.returncode,
                stderr[:500],
            )
            return False
        return True

    except Exception as e:
        logger.warning("event=thumbnail.failed path=%s err=%s", video_path, str(e))
        return False


def _extract_frames_single_process(
    ffmpeg_bin: str, video_path: str, temp_dir: str, duration: float, count: int, max_side: int
) -> List[str]:
    """Evenly sample ``count`` frames with ONE ffmpeg run; return frame paths."""
    out_pattern = os.path.join(temp_dir, "frame_%03d.jpg")

    def _run_series(keyframes_only: bool):
        return media_frames.run_with_software_fallback(
            lambda hw: media_frames.build_frame_series_cmd(
                ffmpeg_bin,
                video_path,
                out_pattern,
                duration,
                count=count,
                max_side=max_side,
                hwaccel=hw,
                keyframes_only=keyframes_only,
            )
        )

    def _collect() -> List[str]:
        return sorted(glob.glob(os.path.join(temp_dir, "frame_*.jpg")))[:count]

    keyframes_only = (duration / count) >= KEYFRAME_ONLY_MIN_INTERVAL
    proc = _run_series(keyframes_only)
    frame_paths = _collect()
    if keyframes_only and not frame_paths:
        logger.debug("event=frames.keyframe_only_retry_full path=%s", video_path)
        proc = _run_series(False)
        frame_paths = _collect()
    if not frame_paths:
        stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        logger.warning(
            "event=frames.series_failed path=%s rc=%s err=%s",
            video_path,
            proc.returncode,
            stderr[:500],
        )
    return frame_paths


def _extract_frames_at_timestamps(
    ffmpeg_bin: str, video_path: str, temp_dir: str, timestamps: List[float], max_side: int
) -> List[str]:
    """Extract one frame per explicit timestamp (fallback path); return paths."""
    frame_paths: List[str] = []
    for i, ts in enumerate(timestamps):
        frame_out = os.path.join(temp_dir, f"frame_{i:03d}.jpg")
        cmd = media_frames.build_timestamp_frame_cmd(
            ffmpeg_bin, video_path, frame_out, ts, max_side
        )
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if result.returncode == 0 and os.path.exists(frame_out):
            frame_paths.append(frame_out)
        else:
            logger.debug("event=frames.extract_failed path=%s ts=%s", video_path, str(ts))
    return frame_paths


def sample_video_frames(
    video_path: str,
    count: int = 30,
    max_side: int = 512,
    timestamps: Optional[List[float]] = None,
) -> List[Image.Image]:
    """
    Extract `count` single-frame images from a video, evenly spaced unless
    explicit `timestamps` are provided. Returns a list of PIL Images in RGB.

    The even-sampling main path uses a single ffmpeg process (D9: fps+scale
    filters emit a numbered frame series in one decode). Explicit timestamps
    fall back to one extraction per instant, since arbitrary points cannot be
    expressed as a uniform sampling rate.
    """
    try:
        try:
            ffmpeg_bin = _resolve_binary("FFMPEG_BIN", "ffmpeg")
        except FileNotFoundError as e:
            logger.warning("event=ffmpeg.missing detail=%s", str(e))
            return []

        duration = get_video_duration(video_path)
        if duration <= 0:
            return []

        temp_dir = tempfile.mkdtemp(prefix="clip_frames_")
        try:
            if timestamps is None:
                frame_paths = _extract_frames_single_process(
                    ffmpeg_bin, video_path, temp_dir, duration, max(1, count), max_side
                )
            else:
                valid_ts = [t for t in timestamps if t >= 0]
                frame_paths = _extract_frames_at_timestamps(
                    ffmpeg_bin, video_path, temp_dir, valid_ts, max_side
                )

            images: List[Image.Image] = []
            for p in frame_paths:
                try:
                    images.append(Image.open(p).convert("RGB"))
                except Exception as e:
                    logger.debug("event=frames.open_failed path=%s err=%s", p, str(e))
            return images
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
    except Exception as e:
        logger.warning("event=frames.sample_failed path=%s err=%s", video_path, str(e))
        return []
