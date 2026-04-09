import logging
import os
import shutil
import subprocess
import tempfile
from typing import List, Optional

from PIL import Image
from backend.utils.ffmpeg_runtime import resolve_binary_path

logger = logging.getLogger("moviegentleman.video")

FRAME_COUNT = 20
GRID_COLS = 5
GRID_ROWS = 4


def _resolve_binary(env_var: str, default_name: str) -> str:
    return resolve_binary_path(env_var, default_name)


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
    Returns True if successful, False otherwise.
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

        temp_dir = tempfile.mkdtemp(prefix="thumb_frames_")
        frame_paths: List[str] = []

        try:
            for i in range(FRAME_COUNT):
                timestamp = duration * i / FRAME_COUNT
                frame_out = os.path.join(temp_dir, f"frame_{i:02d}.jpg")
                cmd = [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    str(timestamp),
                    "-i",
                    video_path,
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    "-y",
                    frame_out,
                ]
                result = subprocess.run(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
                )
                if result.returncode == 0 and os.path.exists(frame_out):
                    frame_paths.append(frame_out)
                else:
                    logger.debug(
                        "event=thumbnail.ffmpeg_extract_failed path=%s ts=%s err=%s",
                        video_path,
                        str(timestamp),
                        (result.stderr or "").strip(),
                    )

            if not frame_paths:
                logger.warning("event=thumbnail.no_frames path=%s", video_path)
                return False

            images = []
            try:
                for path in frame_paths:
                    try:
                        images.append(Image.open(path))
                    except Exception as image_err:
                        logger.debug("event=thumbnail.open_frame_failed path=%s err=%s", path, str(image_err))

                if not images:
                    return False

                tile_width, tile_height = images[0].size
                final_image = Image.new(
                    "RGB",
                    (GRID_COLS * tile_width, GRID_ROWS * tile_height),
                    color="black",
                )

                for i, img in enumerate(images):
                    if i >= GRID_COLS * GRID_ROWS:
                        break
                    col = i % GRID_COLS
                    row = i // GRID_COLS
                    final_image.paste(img, (col * tile_width, row * tile_height))
                    img.close()

                final_image.save(output_path, "JPEG")
                return True
            finally:
                for img in images:
                    try:
                        img.close()
                    except Exception:
                        pass
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    except Exception as e:
        logger.warning("event=thumbnail.failed path=%s err=%s", video_path, str(e))
        return False


def sample_video_frames(
    video_path: str,
    count: int = 30,
    max_side: int = 512,
    timestamps: Optional[List[float]] = None,
) -> List[Image.Image]:
    """
    Extract `count` single-frame images from a video, evenly spaced unless explicit
    `timestamps` are provided. Returns a list of PIL Images in RGB.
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

        if timestamps is None:
            count = max(1, count)
            # Sample midpoints of equal segments
            timestamps = [(duration * (i + 0.5) / count) for i in range(count)]
        else:
            timestamps = [t for t in timestamps if t >= 0]

        temp_dir = tempfile.mkdtemp(prefix="clip_frames_")
        frame_paths: List[str] = []
        try:
            for i, ts in enumerate(timestamps):
                frame_out = os.path.join(temp_dir, f"frame_{i:02d}.jpg")
                cmd = [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    str(ts),
                    "-i",
                    video_path,
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    "-vf",
                    f"scale='min({max_side},iw)':-1",
                    "-y",
                    frame_out,
                ]
                result = subprocess.run(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
                )
                if result.returncode == 0 and os.path.exists(frame_out):
                    frame_paths.append(frame_out)
                else:
                    logger.debug("event=frames.extract_failed path=%s ts=%s", video_path, str(ts))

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
