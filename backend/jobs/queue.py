"""
Enqueue, dedupe, cancel and query helpers over the ``job`` table.

Every function takes an explicit :class:`~sqlmodel.Session` so callers control
the transaction boundary (routers reuse the request session; the scheduler
opens short-lived ones). Cancellation of a *running* job also terminates its
subprocess via a :class:`~backend.media.runner.ProcessRegistry` keyed by the
job id (design D5).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

from sqlmodel import Session, col, select

from backend.jobs.models import (
    Job,
    JobState,
    JobType,
    Priority,
    default_resource_class,
)
from backend.media.runner import ProcessRegistry, registry as default_registry
from backend.models import Movie

#: Job types whose cancellation should converge the owning movie's playability
#: state. Thumbnail (cosmetic) jobs are deliberately excluded — cancelling a
#: thumbnail must not touch ``processing_state``.
_PLAYABILITY_JOB_TYPES = {JobType.PROBE, JobType.OPTIMIZE, JobType.FASTSTART}

#: Non-terminal pipeline states a cancel should reset back to ``none``.
_PENDING_STATES = {"queued", "processing"}


def _find_active_duplicate(session: Session, job_type: str, movie_id: Optional[int]) -> Optional[Job]:
    """Return an existing queued/processing job for the same (type, movie_id)."""
    if movie_id is None:
        return None
    stmt = (
        select(Job)
        .where(Job.type == job_type)
        .where(Job.movie_id == movie_id)
        .where(col(Job.state).in_(JobState.ACTIVE))
        .order_by(col(Job.id))
    )
    return session.exec(stmt).first()


def enqueue(
    session: Session,
    job_type: str,
    *,
    movie_id: Optional[int] = None,
    priority: int = Priority.BATCH,
    resource_class: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    batch_id: Optional[str] = None,
) -> Job:
    """Insert a job, de-duplicating on ``(type, movie_id)`` (design D4).

    When an active (queued or processing) job already exists for the same type
    and movie the existing row is returned unchanged instead of inserting a
    duplicate — this is what stops repeated triggers from silently piling up or
    re-doing work.
    """
    existing = _find_active_duplicate(session, job_type, movie_id)
    if existing is not None:
        return existing

    job = Job(
        type=job_type,
        movie_id=movie_id,
        batch_id=batch_id,
        priority=priority,
        resource_class=resource_class or default_resource_class(job_type),
        state=JobState.QUEUED,
        payload=payload or {},
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def enqueue_batch(
    session: Session,
    job_type: str,
    movie_ids: Sequence[int],
    *,
    priority: int = Priority.BATCH,
    resource_class: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    resource_class_for: Optional[Callable[[int], Optional[str]]] = None,
) -> List[Job]:
    """Expand a batch into N single-movie jobs sharing one ``batch_id``.

    This replaces the old long-running batch loops: the batch is just a label
    over independent jobs, so it schedules and cancels like any other work and
    can interleave with higher-priority interactive jobs.

    ``resource_class_for`` overrides the pool **per movie** (design D8: an
    NVENC-less transcode belongs in ``CPU_HEAVY`` while a remux stays on the
    GPU pool); when it returns ``None`` the batch-level ``resource_class`` (then
    the type default) applies.
    """
    batch_id = uuid.uuid4().hex
    jobs: List[Job] = []
    for movie_id in movie_ids:
        rc = resource_class_for(movie_id) if resource_class_for is not None else None
        jobs.append(
            enqueue(
                session,
                job_type,
                movie_id=movie_id,
                priority=priority,
                resource_class=rc or resource_class,
                payload=payload,
                batch_id=batch_id,
            )
        )
    return jobs


def _terminate_process(job_id: int, registry: ProcessRegistry) -> None:
    registry.terminate(str(job_id))


def _reconcile_cancelled_movie(session: Session, job: Job) -> None:
    """Converge a movie's pipeline state after one of its jobs is cancelled.

    Shared by every cancellation path (``cancel_job`` is the single funnel that
    ``cancel_batch`` / ``cancel_all`` / ``compat.cancel_batches`` all route
    through, so the reconciliation lives here once rather than four times).

    When a probe/optimize/faststart job is cancelled the movie is no longer
    being processed: if it was still ``queued`` or ``processing`` its state is
    reset to ``none`` so the UI stops showing a stuck "處理中" badge. ``web_ready``
    is left untouched — a file that was already browser-playable stays playable,
    and one that was not stays gated. The row change is staged on ``session``;
    the caller owns the commit.
    """
    if job.type not in _PLAYABILITY_JOB_TYPES or job.movie_id is None:
        return
    movie = session.get(Movie, job.movie_id)
    if movie is not None and movie.processing_state in _PENDING_STATES:
        movie.processing_state = "none"
        session.add(movie)


def cancel_job(
    session: Session,
    job_id: int,
    *,
    registry: Optional[ProcessRegistry] = None,
) -> bool:
    """Cancel a single job.

    * ``queued`` → set straight to ``cancelled`` (it never starts).
    * ``processing`` → mark ``cancelled`` and terminate its child process so
      the running ffmpeg actually stops (design D5).

    Returns ``True`` if a non-terminal job was transitioned.
    """
    reg = registry or default_registry
    job = session.get(Job, job_id)
    if job is None or job.state in JobState.TERMINAL:
        return False

    was_processing = job.state == JobState.PROCESSING
    job.state = JobState.CANCELLED
    job.finished_at = datetime.now(timezone.utc)
    job.detail = "Cancelled"
    session.add(job)
    _reconcile_cancelled_movie(session, job)
    session.commit()

    if was_processing:
        _terminate_process(job_id, reg)
    return True


def cancel_batch(
    session: Session,
    batch_id: str,
    *,
    registry: Optional[ProcessRegistry] = None,
) -> int:
    """Cancel every non-terminal job in a batch; returns the count cancelled."""
    stmt = (
        select(Job)
        .where(Job.batch_id == batch_id)
        .where(col(Job.state).in_(JobState.ACTIVE))
    )
    jobs = session.exec(stmt).all()
    count = 0
    for job in jobs:
        if cancel_job(session, job.id, registry=registry):
            count += 1
    return count


def cancel_all(
    session: Session,
    *,
    registry: Optional[ProcessRegistry] = None,
) -> int:
    """Cancel every queued/processing job; returns the count cancelled."""
    stmt = select(Job).where(col(Job.state).in_(JobState.ACTIVE))
    jobs = session.exec(stmt).all()
    count = 0
    for job in jobs:
        if cancel_job(session, job.id, registry=registry):
            count += 1
    return count


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def get_active_jobs(session: Session) -> List[Job]:
    """Return all queued/processing jobs, dispatch order (priority, id)."""
    stmt = (
        select(Job)
        .where(col(Job.state).in_(JobState.ACTIVE))
        .order_by(col(Job.priority), col(Job.id))
    )
    return list(session.exec(stmt).all())


def get_jobs_for_movie(session: Session, movie_id: int) -> List[Job]:
    """Return all jobs for a movie, newest first."""
    stmt = (
        select(Job)
        .where(Job.movie_id == movie_id)
        .order_by(col(Job.id).desc())
    )
    return list(session.exec(stmt).all())


def get_batch_summary(session: Session, batch_id: str) -> Dict[str, Any]:
    """Return per-state counts for a batch plus the total."""
    stmt = select(Job).where(Job.batch_id == batch_id)
    jobs = session.exec(stmt).all()
    counts: Dict[str, int] = {
        JobState.QUEUED: 0,
        JobState.PROCESSING: 0,
        JobState.DONE: 0,
        JobState.FAILED: 0,
        JobState.CANCELLED: 0,
    }
    for job in jobs:
        counts[job.state] = counts.get(job.state, 0) + 1
    return {"batch_id": batch_id, "total": len(jobs), "counts": counts}
