"""
Fallback hover-preview throttling + disk LRU cache (design D10).

``GET /movies/{id}/preview`` remains the fallback for movies without a sprite
sheet, but it spawns one ffmpeg per request — so it is now gated by:

* :data:`PREVIEW_SEMAPHORE` — at most :data:`PREVIEW_CONCURRENCY` concurrent
  extractions process-wide. Callers wait briefly then get 429: hover requests
  are ephemeral (the frontend aborts stale ones), so queuing them would only
  serialize dead work and pin request threads.
* a disk cache under ``<project>/cache/previews`` (override with
  ``MG_PREVIEW_CACHE_DIR``). Keys are ``movie_id + timestamp snapped to a
  duration/100 grid + width`` — the same granularity a sprite sheet would use,
  so repeated scrubbing lands on a small, highly-reusable set of frames.
  Eviction is global LRU by file mtime capped at :data:`MAX_CACHE_FILES`
  (one flat scan; simpler than per-movie quotas and bounded either way).
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Optional

logger = logging.getLogger("moviegentleman.preview_cache")

PREVIEW_CONCURRENCY = 2
PREVIEW_SEMAPHORE = threading.Semaphore(PREVIEW_CONCURRENCY)
#: Seconds a request waits for a slot before giving up with 429.
PREVIEW_ACQUIRE_TIMEOUT = 2.0

MAX_CACHE_FILES = 512
_CACHE_DIR_ENV = "MG_PREVIEW_CACHE_DIR"


def cache_dir() -> str:
    """Cache directory: env override, else ``<project root>/cache/previews``."""
    override = os.environ.get(_CACHE_DIR_ENV)
    if override:
        return override
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(project_root, "cache", "previews")


def snap_time(t: float, duration: float) -> float:
    """Snap ``t`` onto the sprite-equivalent grid (``max(1s, duration/100)``)."""
    granularity = max(1.0, duration / 100.0)
    snapped = round(t / granularity) * granularity
    return max(0.0, min(snapped, max(0.0, duration - 0.05)))


def _key_path(movie_id: int, t: float, width: int) -> str:
    return os.path.join(cache_dir(), f"m{movie_id}_t{t:.2f}_w{width}.jpg")


def get(movie_id: int, t: float, width: int) -> Optional[bytes]:
    """Return cached JPEG bytes (touching LRU recency) or ``None`` on miss."""
    path = _key_path(movie_id, t, width)
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        os.utime(path, None)  # refresh mtime → most-recently-used
        return data or None
    except OSError:
        return None


def put(movie_id: int, t: float, width: int, data: bytes) -> None:
    """Store JPEG bytes (atomic replace), then evict past the global cap."""
    if not data:
        return
    directory = cache_dir()
    path = _key_path(movie_id, t, width)
    tmp = path + ".tmp"
    try:
        os.makedirs(directory, exist_ok=True)
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except OSError as exc:
        logger.debug("event=preview_cache.write_failed path=%s err=%s", path, exc)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return
    _evict(directory)


def _evict(directory: str) -> None:
    """Drop the oldest-mtime entries beyond :data:`MAX_CACHE_FILES` (best effort)."""
    try:
        entries = [
            e for e in os.scandir(directory)
            if e.is_file() and e.name.endswith(".jpg")
        ]
    except OSError:
        return
    excess = len(entries) - MAX_CACHE_FILES
    if excess <= 0:
        return
    def _mtime(e):
        try:
            return e.stat().st_mtime
        except OSError:
            return 0.0
    for entry in sorted(entries, key=_mtime)[:excess]:
        try:
            os.remove(entry.path)
        except OSError:
            pass


def purge_movie(movie_id: int) -> None:
    """Remove every cached frame of one movie (called on movie deletion)."""
    prefix = f"m{movie_id}_t"
    try:
        entries = list(os.scandir(cache_dir()))
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith(prefix) and entry.name.endswith(".jpg"):
            try:
                os.remove(entry.path)
            except OSError:
                pass
