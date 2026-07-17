"""
Job handlers: thin adapters wrapping existing single-movie media operations.

Each handler translates a :class:`~backend.jobs.context.JobContext` into a call
to the corresponding service primitive and reports the outcome by returning
(success) or raising :class:`JobExecutionError` (failure). The ``probe`` handler
(WP2) writes ``media_info`` and drives the pipeline follow-ups; ``optimize`` now
uses the D7 policy (see :func:`backend.services.optimize_service._optimize_movie_once`).
ffmpeg is launched through the cancellable process registry (keyed by job id)
so a cancel can terminate it.

Batch operations are not handlers — a batch is expanded into N single-movie
jobs at enqueue time (see :func:`backend.jobs.queue.enqueue_batch`).
"""

from __future__ import annotations

import logging
import os
from dataclasses import asdict
from typing import Any, Callable, Dict

from sqlmodel import Session

from backend.jobs.context import JobContext, JobExecutionError, JobRequeue
from backend.jobs.models import Job, JobType, ResourceClass
from backend.media.probe import probe_media
from backend.models import Movie
from backend.services import optimize_service, pipeline, sprite_service
from backend.utils.mp4_atoms import is_probably_faststart_mp4, mp4_top_level_atom_summary
from backend.utils.video import generate_thumbnail

logger = logging.getLogger("moviegentleman.handlers")


def _require_movie(session: Session, movie_id) -> Movie:
    movie = session.get(Movie, movie_id) if movie_id is not None else None
    if movie is None or not movie.path:
        raise JobExecutionError("Movie not found")
    if not os.path.exists(movie.path):
        raise JobExecutionError("Video file not found")
    return movie


def _mark_movie_failed(engine: Any, movie_id, message: str) -> None:
    """Best-effort: record a terminal ``failed`` state + error on the movie.

    Guarantees a handler exception never leaves a movie stuck in ``queued`` /
    ``processing`` (F2). ``web_ready`` is intentionally *not* touched — a file
    that was already browser-playable stays playable even if a later
    optimisation step fails; only ``processing_state`` / ``last_error`` reflect
    the failure. When the movie is absent from the DB there is nothing to write
    and the caller simply re-raises.
    """
    if movie_id is None:
        return
    try:
        with Session(engine) as session:
            movie = session.get(Movie, movie_id)
            if movie is not None:
                movie.processing_state = "failed"
                movie.last_error = (message or "Failed")[:500]
                session.add(movie)
                session.commit()
    except Exception:  # noqa: BLE001 — never mask the original failure
        logger.exception("event=handler.mark_failed_error movie_id=%s", movie_id)


def probe_handler(ctx: JobContext) -> None:
    """Probe a single movie, persist ``media_info``, and enqueue follow-ups.

    On success the movie's ``media_info`` is written and
    :func:`backend.services.pipeline.schedule_post_probe` decides the D7
    follow-up work (thumbnail / optimize). Any failure (missing file, probe
    error) marks the movie ``failed`` with ``last_error`` (F2) before the job is
    failed. A pre-check honours a cancel that arrived between dispatch and
    execution (F3), narrowing the cancellation window.
    """
    try:
        if ctx.is_cancelled():
            return  # cancelled before we started — do no work

        with Session(ctx.engine) as session:
            movie = _require_movie(session, ctx.movie_id)
            path = movie.path
            job = session.get(Job, ctx.job_id)
            priority = job.priority if job is not None else 0
            batch_id = job.batch_id if job is not None else None

        try:
            info = probe_media(path)
        except Exception as exc:  # noqa: BLE001 — surface as a job failure
            raise JobExecutionError(f"probe failed: {exc}")

        with Session(ctx.engine) as session:
            movie = session.get(Movie, ctx.movie_id)
            if movie is None:
                raise JobExecutionError("Movie not found")
            movie.media_info = asdict(info)
            session.add(movie)
            session.commit()
            action = pipeline.schedule_post_probe(
                session,
                movie,
                info,
                priority=priority,
                batch_id=batch_id,
                generate_thumbnail=bool(ctx.payload.get("generate_thumbnail", True)),
            )
    except Exception as exc:  # noqa: BLE001 — F2: always land the movie in a terminal state
        _mark_movie_failed(ctx.engine, ctx.movie_id, str(exc))
        raise

    # Nudge the dispatcher so the just-enqueued follow-ups start without waiting
    # for the next poll (inert in tests where no singleton scheduler runs).
    from backend.jobs.scheduler import notify_scheduler

    notify_scheduler()
    ctx.update(detail=f"Probed (action={action})", progress=100.0, extra={"action": action})


def _enqueue_sprite_after_optimize(ctx: JobContext) -> None:
    """Best-effort D10 follow-up: queue the sprite job for a finished optimize.

    Inherits the optimize job's priority and batch id (same convention as
    ``schedule_post_probe`` follow-ups) so an import batch stays one
    cancellable unit. Never raises — the sprite is cosmetic and must not turn
    an already-successful optimize into a failure.
    """
    try:
        with Session(ctx.engine) as session:
            job = session.get(Job, ctx.job_id)
            priority = job.priority if job is not None else 0
            batch_id = job.batch_id if job is not None else None
            movie = session.get(Movie, ctx.movie_id) if ctx.movie_id is not None else None
            pipeline.maybe_enqueue_sprite(session, movie, priority=priority, batch_id=batch_id)

        from backend.jobs.scheduler import notify_scheduler

        notify_scheduler()
    except Exception:  # noqa: BLE001 — cosmetic follow-up, log and move on
        logger.exception("event=sprite.enqueue_failed movie_id=%s", ctx.movie_id)


def optimize_handler(ctx: JobContext) -> None:
    """Optimise a single movie (transcode or faststart), tracked for cancel.

    A ``stop_checker`` (``ctx.is_cancelled``) is threaded into the transcode
    ladder so a cancel aborts the current attempt instead of silently falling
    back to the next encoder (F3). A cancellation returns a ``stopped`` result
    and is *not* treated as a failure — the cancel path owns the terminal state.
    A GPU-pool job whose NVENC variants are exhausted returns a ``requeue``
    result: the handler raises :class:`JobRequeue` so the scheduler moves it to
    the ``CPU_HEAVY`` pool with ``force_x264`` (F1) — neither success nor failure,
    so the movie is *not* marked failed. Any genuine exception marks the movie
    ``failed`` (F2). On success the D10 sprite job is enqueued (cancel / failure /
    requeue paths deliberately do not).
    """
    force_x264 = bool(ctx.payload.get("force_x264", False))
    try:
        with Session(ctx.engine) as session:
            movie = _require_movie(session, ctx.movie_id)
            result = optimize_service._optimize_movie_once(
                session,
                movie,
                status_callback=ctx.status_callback,
                job_id=ctx.job_id,
                stop_checker=ctx.is_cancelled,
                force_x264=force_x264,
            )
        extra = {
            "action": result.get("action"),
            "output_path": result.get("output_path", ""),
            "overwritten": bool(result.get("overwritten", False)),
        }
        if result.get("stopped"):
            # Cancelled mid-run: the cancel path already converged movie + job state.
            ctx.update(detail=result.get("details") or "Stopped by user", extra=extra)
            return
        if result.get("requeue"):
            # F1: NVENC exhausted in the GPU pool — requeue into CPU_HEAVY to run
            # x264 there instead of blocking a GPU slot. Not a failure.
            raise JobRequeue(
                ResourceClass.CPU_HEAVY,
                {"force_x264": True, "fallback_reason": result.get("fallback_reason", "")},
            )
        if not result.get("ok"):
            ctx.update(extra=extra)
            raise JobExecutionError(result.get("details") or "Optimization failed")
        ctx.update(detail=result.get("details") or "Completed", progress=100.0, extra=extra)
        _enqueue_sprite_after_optimize(ctx)
    except JobRequeue:
        raise  # requeue is neither success nor failure — must NOT mark movie failed
    except Exception as exc:  # noqa: BLE001 — F2: always land the movie in a terminal state
        _mark_movie_failed(ctx.engine, ctx.movie_id, str(exc))
        raise


def faststart_handler(ctx: JobContext) -> None:
    """Faststart-remux a single movie into a streamable MP4, tracked for cancel.

    A non-mp4 source is transcoded into mp4; on an NVENC machine that runs in the
    GPU pool (F2 routing), so an exhausted-NVENC x264 fallback raises
    :class:`JobRequeue` to move the job into ``CPU_HEAVY`` with ``force_x264``
    (F1) rather than burn a GPU slot on a software encode. An mp4 source is a
    stream-copy remux with no such fallback.
    """
    if ctx.is_cancelled():
        return  # F3: cancelled between dispatch and execution — do no work
    overwrite = bool(ctx.payload.get("overwrite", True))
    force_x264 = bool(ctx.payload.get("force_x264", False))
    with Session(ctx.engine) as session:
        movie = _require_movie(session, ctx.movie_id)
        in_path = movie.path

    base, ext = os.path.splitext(in_path)
    ext_lower = ext.lower()
    effective_overwrite = overwrite and ext_lower == ".mp4"
    if effective_overwrite != overwrite:
        # Legacy shape reported the *effective* overwrite once known.
        ctx.update(extra={"overwrite": effective_overwrite})

    # Skip work already done (idempotent — safe to re-run after recovery).
    if ext_lower == ".mp4":
        summary = mp4_top_level_atom_summary(in_path, max_scan_bytes=64 * 1024 * 1024)
        is_fragmented = bool(summary.get("is_fragmented"))
        if is_probably_faststart_mp4(in_path) and not is_fragmented:
            ctx.update(detail="Already optimized", progress=100.0, extra={"output_path": in_path})
            return
    else:
        out_path = base + ".faststart.mp4"
        if os.path.exists(out_path):
            ctx.update(detail="Already optimized", progress=100.0, extra={"output_path": out_path})
            return

    ctx.update(detail="Optimizing..." if ext_lower == ".mp4" else "Transcoding to MP4...")
    ok, out_path, details = optimize_service._run_faststart_remux(
        in_path, overwrite=effective_overwrite, job_id=ctx.job_id,
        stop_checker=ctx.is_cancelled, force_x264=force_x264,
    )
    if details == optimize_service.STOPPED_BY_USER:
        ctx.update(detail=details)
        return  # cancelled mid-run — not a failure
    if optimize_service.is_requeue_signal(details):
        # F1: NVENC exhausted in the GPU pool — requeue into CPU_HEAVY (force_x264).
        raise JobRequeue(
            ResourceClass.CPU_HEAVY,
            {"force_x264": True, "fallback_reason": optimize_service.requeue_reason(details)},
        )
    if not ok:
        raise JobExecutionError(details or "Faststart remux failed")
    ctx.update(detail=details or "Completed", progress=100.0, extra={"output_path": out_path})


def thumbnail_handler(ctx: JobContext) -> None:
    """Generate the contact-sheet thumbnail for a single movie."""
    force = bool(ctx.payload.get("force", False))
    with Session(ctx.engine) as session:
        movie = _require_movie(session, ctx.movie_id)
        video_path = movie.path

    thumb_path = os.path.splitext(video_path)[0] + ".jpg"
    if (not force) and os.path.exists(thumb_path):
        ctx.update(detail="Already exists", progress=100.0)
        return

    ctx.update(detail=f"Processing: {os.path.basename(video_path)}")
    ok = generate_thumbnail(video_path, thumb_path)
    if not ok:
        raise JobExecutionError("Thumbnail generation failed (check ffmpeg/logs)")
    ctx.update(detail="Completed", progress=100.0)


def sprite_handler(ctx: JobContext) -> None:
    """Generate the hover-preview sprite sheet + JSON index (design D10).

    Idempotent: a sheet newer than the video is left alone (``force`` in the
    payload overrides). Like ``thumbnail``, a sprite failure fails the job but
    never marks the movie ``failed`` — sprites are cosmetic and the movie's
    playability state belongs to the probe/optimize pipeline.
    """
    if ctx.is_cancelled():
        return  # F3: cancelled between dispatch and execution — do no work
    force = bool(ctx.payload.get("force", False))
    with Session(ctx.engine) as session:
        movie = _require_movie(session, ctx.movie_id)
        video_path = movie.path
        duration = (movie.media_info or {}).get("duration")

    if (not force) and sprite_service.is_sprite_fresh(video_path):
        ctx.update(detail="Already exists", progress=100.0)
        return

    ctx.update(detail=f"Sprite: {os.path.basename(video_path)}")
    try:
        meta = sprite_service.generate_sprite(video_path, duration=duration)
    except sprite_service.SpriteError as exc:
        raise JobExecutionError(str(exc))
    ctx.update(
        detail="Completed",
        progress=100.0,
        extra={"count": meta["count"], "cols": meta["cols"], "rows": meta["rows"]},
    )


def default_handlers() -> Dict[str, Callable[[JobContext], None]]:
    """Return the production handler registry."""
    return {
        JobType.PROBE: probe_handler,
        JobType.OPTIMIZE: optimize_handler,
        JobType.FASTSTART: faststart_handler,
        JobType.THUMBNAIL: thumbnail_handler,
        JobType.SPRITE: sprite_handler,
    }
