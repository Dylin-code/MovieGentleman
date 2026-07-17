"""
Import → probe → (thumbnail / optimize) pipeline orchestration (WP2 / T2.2).

The pipeline turns a freshly-imported (or backfilled) movie into a
browser-playable one with no manual steps:

* :func:`enqueue_import_pipeline` — enqueue one ``probe`` job per movie (sharing
  a batch id) and mark each movie ``queued``.
* :func:`schedule_post_probe` — called by the probe handler once a movie has
  been probed; it applies the D7 policy (:func:`backend.media.policy.decide_action`)
  to decide the follow-up work: a ``thumbnail`` job when the contact sheet is
  missing, an ``optimize`` job when the file is not already web-ready, and a
  ``sprite`` job (D10 hover previews) when the file needs no optimizing — a
  file that *does* optimize gets its sprite enqueued by the optimize handler
  on success instead, so the sheet reflects the final output. The follow-ups
  inherit the probe job's priority and batch id so an import batch stays one
  coherent, cancellable unit.

Keeping the decision here (rather than in the thin job handler) means the whole
"what happens after a probe" policy lives in one testable place.
"""

from __future__ import annotations

import os
from typing import List, Optional, Sequence

from sqlmodel import Session

from backend.jobs.models import Job, JobType, Priority, ResourceClass
from backend.jobs.queue import enqueue, enqueue_batch
from backend.media.capabilities import detect_capabilities
from backend.media.policy import decide_action, is_browser_compatible, needs_downscale
from backend.media.probe import MediaInfo
from backend.models import Movie
from backend.services import sprite_service


def optimize_resource_class(info: Optional[MediaInfo]) -> str:
    """Resource pool for an ``optimize`` job on ``info`` (design D2/D8).

    A job that will actually transcode (``decide_action == 'transcode'`` or a
    downscale overlay) on a machine **without** NVENC must run x264 on the CPU;
    those go to the single-slot ``CPU_HEAVY`` pool so software encodes cannot
    pile up or starve interactive work. Everything else — NVENC transcodes,
    remuxes, and jobs whose media is not yet probed (``info is None``) — stays on
    the ``GPU`` pool (the historical default).
    """
    if info is None:
        return ResourceClass.GPU
    will_transcode = decide_action(info) == "transcode" or needs_downscale(info)[0]
    if will_transcode and not detect_capabilities().has_nvenc:
        return ResourceClass.CPU_HEAVY
    return ResourceClass.GPU


def faststart_resource_class(path_or_movie) -> str:
    """Resource pool for a ``faststart`` job (design D2/D8, F2).

    A ``faststart`` on an mp4 source is a cheap moov-relocating stream copy, so
    it belongs in the ``LIGHT`` pool. A non-mp4 source must be *transcoded* into
    mp4, so — mirroring :func:`optimize_resource_class` — it lands on the ``GPU``
    pool when NVENC is available and the single-slot ``CPU_HEAVY`` pool (software
    x264) otherwise, so a software transcode never floods the box. Accepts either
    a path string or a :class:`~backend.models.Movie`.
    """
    path = getattr(path_or_movie, "path", path_or_movie) or ""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".mp4":
        return ResourceClass.LIGHT
    return ResourceClass.GPU if detect_capabilities().has_nvenc else ResourceClass.CPU_HEAVY


def _media_info_from_movie(movie: Optional[Movie]) -> Optional[MediaInfo]:
    """Rebuild the probed :class:`MediaInfo` from ``movie.media_info`` (or None)."""
    raw = getattr(movie, "media_info", None) if movie is not None else None
    if not raw:
        return None
    try:
        return MediaInfo(**raw)
    except TypeError:
        return None


def optimize_resource_class_for_movie(movie: Optional[Movie]) -> str:
    """Resource pool for an ``optimize`` job keyed off a movie's stored probe."""
    return optimize_resource_class(_media_info_from_movie(movie))


def maybe_enqueue_sprite(
    session: Session,
    movie: Optional[Movie],
    *,
    priority: int,
    batch_id: Optional[str],
) -> Optional[Job]:
    """Enqueue a D10 ``sprite`` job unless a fresh sheet already exists.

    Single funnel for both entry points — "probe said the file needs nothing"
    and "optimize just finished" — so the freshness gate and the
    priority/batch inheritance convention live in exactly one place. Returns
    the job (or ``None`` when skipped).
    """
    if movie is None or movie.id is None or not movie.path:
        return None
    if sprite_service.is_sprite_fresh(movie.path):
        return None
    return enqueue(
        session,
        JobType.SPRITE,
        movie_id=movie.id,
        priority=priority,
        batch_id=batch_id,
        payload={"force": False},
    )


def enqueue_import_pipeline(
    session: Session,
    movie_ids: Sequence[int],
    *,
    priority: int = Priority.IMPORT,
    generate_thumbnail: bool = True,
) -> List[Job]:
    """Enqueue a ``probe`` job for each movie and mark the movies ``queued``.

    All probe jobs share one ``batch_id`` so the import (or backfill) can be
    tracked and cancelled as a unit. Movies with an already-active probe job
    are de-duplicated by :func:`~backend.jobs.queue.enqueue`. Returns the probe
    jobs (existing rows included).
    """
    ids = [int(m) for m in movie_ids if m is not None]
    if not ids:
        return []

    jobs = enqueue_batch(
        session,
        JobType.PROBE,
        ids,
        priority=priority,
        payload={"generate_thumbnail": generate_thumbnail},
    )

    for movie_id in ids:
        movie = session.get(Movie, movie_id)
        if movie is not None:
            movie.processing_state = "queued"
            movie.last_error = None
            session.add(movie)
    session.commit()
    return jobs


def schedule_post_probe(
    session: Session,
    movie: Movie,
    info: MediaInfo,
    *,
    priority: int,
    batch_id: str | None,
    generate_thumbnail: bool = True,
) -> str:
    """Enqueue thumbnail/optimize follow-ups for a just-probed ``movie``.

    Returns the D7 action (``none`` / ``remux`` / ``transcode``). The movie's
    ``web_ready`` / ``processing_state`` reflect the decision:

    * ``web_ready`` is *browser compatibility* only (F4) — a compatible file is
      playable right now even if it still needs a faststart remux or a downscale.
    * An ``optimize`` job is enqueued whenever the file is not already ideal,
      i.e. ``decide_action != 'none'`` **or** it exceeds the downscale threshold
      (F5). Such a movie plays immediately (when compatible) while it optimises
      in the background, so it stays ``queued`` but is not gated in the UI.
    * A file that needs nothing becomes ``ready`` immediately.
    """
    action = decide_action(info)
    compatible, _ = is_browser_compatible(info)
    downscale, _ = needs_downscale(info)
    needs_optimize = action != "none" or downscale

    thumb_path = os.path.splitext(movie.path)[0] + ".jpg"
    if generate_thumbnail and not os.path.exists(thumb_path):
        enqueue(
            session,
            JobType.THUMBNAIL,
            movie_id=movie.id,
            priority=priority,
            batch_id=batch_id,
            payload={"force": False},
        )

    if not needs_optimize:
        # The file is final as-is — its sprite sheet can be built right away.
        # (When an optimize runs, the sprite waits for the optimized output:
        # the optimize handler enqueues it on success.)
        maybe_enqueue_sprite(session, movie, priority=priority, batch_id=batch_id)
        movie.web_ready = True
        movie.processing_state = "ready"
        movie.last_error = None
    else:
        enqueue(
            session,
            JobType.OPTIMIZE,
            movie_id=movie.id,
            priority=priority,
            batch_id=batch_id,
            resource_class=optimize_resource_class(info),
        )
        movie.web_ready = compatible
        movie.processing_state = "queued"

    session.add(movie)
    session.commit()
    return action
