"""
Hover-preview sprite sheets (design D10).

A ``sprite`` job renders, once and offline, a tiled JPEG of up to
``SPRITE_MAX_FRAMES`` evenly-spaced frames plus a JSON index describing the
grid, so the frontend can show scrub previews with pure CSS
``background-position`` — no per-hover ffmpeg spawn. Files live next to the
video as ``{base}.sprite.jpg`` / ``{base}.sprite.json``.

Geometry: ``interval = duration / count`` where ``count`` is 100 (10x10 grid)
capped so the interval never drops below :data:`SPRITE_MIN_INTERVAL` — a 30s
clip gets 30 one-second tiles (10x3), not 100 near-identical ones. The tile
height follows the source aspect ratio (width fixed at
:data:`SPRITE_TILE_WIDTH`) and is measured from the rendered sheet, so the
JSON is always consistent with the actual JPEG.

Rendering reuses the D9 single-process contact-sheet builder
(:func:`backend.media.frames.build_contact_sheet_cmd`) including the
hwaccel→software retry and the keyframe-only fast path for coarse intervals.
"""

from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

from PIL import Image

from backend.media import frames as media_frames
from backend.utils.video import (
    KEYFRAME_ONLY_MIN_INTERVAL,
    _resolve_binary,
    get_video_duration,
)

logger = logging.getLogger("moviegentleman.sprite")

SPRITE_VERSION = 1
SPRITE_COLS = 10
SPRITE_MAX_FRAMES = 100  # full grid: 10 x 10
SPRITE_TILE_WIDTH = 160
#: Never sample finer than this — short clips get fewer, still-distinct tiles.
SPRITE_MIN_INTERVAL = 1.0

JPG_SUFFIX = ".sprite.jpg"
JSON_SUFFIX = ".sprite.json"


class SpriteError(Exception):
    """Raised when a sprite sheet cannot be generated."""


@dataclass(frozen=True)
class SpriteLayout:
    """Grid geometry for one sprite sheet."""

    count: int
    cols: int
    rows: int
    interval: float


def sprite_layout(duration: float) -> SpriteLayout:
    """Compute the tile grid for a clip of ``duration`` seconds.

    ``count = min(100, floor(duration / SPRITE_MIN_INTERVAL))`` (at least 1),
    so clips shorter than 100s take one tile per second instead of padding a
    10x10 grid with duplicates. Columns cap at :data:`SPRITE_COLS`; the row
    count shrinks to fit.
    """
    if duration <= 0:
        raise ValueError(f"duration must be positive, got {duration!r}")
    count = min(SPRITE_MAX_FRAMES, max(1, int(duration / SPRITE_MIN_INTERVAL)))
    cols = min(SPRITE_COLS, count)
    rows = math.ceil(count / cols)
    return SpriteLayout(count=count, cols=cols, rows=rows, interval=duration / count)


def sprite_paths(video_path: str) -> tuple[str, str]:
    """Return ``({base}.sprite.jpg, {base}.sprite.json)`` for ``video_path``."""
    base = os.path.splitext(video_path)[0]
    return base + JPG_SUFFIX, base + JSON_SUFFIX


def sprite_jpg_path(video_path: str) -> str:
    return sprite_paths(video_path)[0]


def sprite_json_path(video_path: str) -> str:
    return sprite_paths(video_path)[1]


def is_sprite_fresh(video_path: str) -> bool:
    """True when both sprite files exist and are newer than the video.

    This is the idempotency gate: re-running the job on an unchanged video is
    a no-op, while a re-encoded (mtime-bumped) video invalidates the sheet.
    """
    jpg, meta = sprite_paths(video_path)
    try:
        video_mtime = os.path.getmtime(video_path)
        return (
            os.path.getmtime(jpg) > video_mtime
            and os.path.getmtime(meta) > video_mtime
        )
    except OSError:
        return False


def load_sprite_meta(video_path: str) -> Optional[Dict[str, Any]]:
    """Read and minimally validate the JSON index; ``None`` if absent/corrupt."""
    try:
        with open(sprite_json_path(video_path), "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    required = {"version", "cols", "rows", "count", "interval", "tile_width", "tile_height", "duration"}
    if not required.issubset(meta):
        return None
    return meta


def generate_sprite(video_path: str, duration: Optional[float] = None) -> Dict[str, Any]:
    """Render ``{base}.sprite.jpg`` + ``.sprite.json``; return the meta dict.

    The sheet is written to a temp name and moved into place, and the JSON is
    written last — a crash mid-way never leaves a pair that passes
    :func:`is_sprite_fresh`. Raises :class:`SpriteError` on any failure.
    """
    try:
        ffmpeg_bin = _resolve_binary("FFMPEG_BIN", "ffmpeg")
    except FileNotFoundError as exc:
        raise SpriteError(f"ffmpeg not available: {exc}")

    if not duration or duration <= 0:
        duration = get_video_duration(video_path)
    if duration <= 0:
        raise SpriteError("video duration unavailable")

    layout = sprite_layout(duration)
    jpg_path, json_path = sprite_paths(video_path)
    tmp_jpg = os.path.splitext(video_path)[0] + ".sprite.tmp.jpg"

    def _run_sheet(keyframes_only: bool):
        return media_frames.run_with_software_fallback(
            lambda hw: media_frames.build_contact_sheet_cmd(
                ffmpeg_bin,
                video_path,
                tmp_jpg,
                duration,
                frames=layout.count,
                cols=layout.cols,
                rows=layout.rows,
                tile_width=SPRITE_TILE_WIDTH,
                hwaccel=hw,
                keyframes_only=keyframes_only,
            )
        )

    try:
        keyframes_only = layout.interval >= KEYFRAME_ONLY_MIN_INTERVAL
        proc = _run_sheet(keyframes_only)
        if keyframes_only and (proc.returncode != 0 or not os.path.exists(tmp_jpg)):
            # Sparse/pathological keyframes can starve the tile filter —
            # fall back to one full decode (mirrors generate_thumbnail).
            logger.debug("event=sprite.keyframe_only_retry_full path=%s", video_path)
            proc = _run_sheet(False)
        if proc.returncode != 0 or not os.path.exists(tmp_jpg):
            stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            raise SpriteError(f"ffmpeg sprite render failed (rc={proc.returncode}): {stderr[:300]}")

        try:
            with Image.open(tmp_jpg) as sheet:
                sheet_w, sheet_h = sheet.size
        except Exception as exc:  # corrupt/truncated ffmpeg output
            raise SpriteError(f"sprite sheet unreadable: {exc}")
        os.replace(tmp_jpg, jpg_path)
    finally:
        if os.path.exists(tmp_jpg):
            try:
                os.remove(tmp_jpg)
            except OSError:
                pass

    meta: Dict[str, Any] = {
        "version": SPRITE_VERSION,
        "cols": layout.cols,
        "rows": layout.rows,
        "count": layout.count,
        "interval": round(layout.interval, 6),
        "tile_width": sheet_w // layout.cols,
        "tile_height": sheet_h // layout.rows,
        "duration": round(float(duration), 6),
        # Cache-bust token (F3): the sheet jpg's mtime as an int epoch. The jpg is
        # served with a long cache, so the frontend appends this as ?v= to the
        # background-image URL — a regenerated sheet bumps it and dodges the cache.
        "generated_at": int(os.path.getmtime(jpg_path)),
    }
    tmp_json = json_path + ".tmp"
    try:
        with open(tmp_json, "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
        os.replace(tmp_json, json_path)
    except OSError as exc:
        try:
            os.remove(tmp_json)
        except OSError:
            pass
        raise SpriteError(f"cannot write sprite index: {exc}")

    logger.info(
        "event=sprite.generated path=%s count=%s grid=%sx%s interval=%.2fs",
        video_path, layout.count, layout.cols, layout.rows, layout.interval,
    )
    return meta
