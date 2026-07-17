"""
D11 compatibility layer — legacy status endpoints backfilled from the job table.

The old endpoints (``/{id}/optimize-status``, ``/optimize/batch-status``, …)
used to read in-memory :class:`~backend.services.status_manager.StatusManager`
dicts. Job-queue work no longer writes those dicts, so during the transition
period this module reconstructs the exact legacy response shapes from ``job``
rows instead. Field sets are kept identical to the old dicts, field by field;
only free-text values may differ (e.g. "Queued..." while a job waits for a
worker slot, a state the old synchronous tasks never exposed).

Everything here is read-only over the job table except :func:`cancel_batches`,
which backs the legacy "stop" endpoints (stop == cancel in the job world).
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from sqlmodel import Session, col, select

from backend.jobs.models import Job, JobState, JobType
from backend.jobs.queue import cancel_batch
from backend.models import Movie

#: Job details that mean "nothing needed doing" — the legacy batch counters
#: reported these as ``skipped`` rather than ``processed``.
_SKIP_DETAILS = {
    "Already optimized",
    "Already exists",
    "No optimization needed",
    "Optimization skipped: size not reduced",
}


# ---------------------------------------------------------------------------
# Row helpers
# ---------------------------------------------------------------------------

def _latest_job(session: Session, job_type: str, movie_id: int) -> Optional[Job]:
    stmt = (
        select(Job)
        .where(Job.type == job_type)
        .where(Job.movie_id == movie_id)
        .order_by(col(Job.id).desc())
    )
    return session.exec(stmt).first()

def _job_details(job: Job) -> str:
    if job.state == JobState.QUEUED:
        return job.detail or "Queued..."
    if job.state == JobState.PROCESSING:
        return job.detail or "Starting..."
    if job.state == JobState.DONE:
        return job.detail or "Completed"
    if job.state == JobState.FAILED:
        return job.error or job.detail or "Failed"
    return job.detail or "Cancelled"

def _movie_label(session: Session, movie_id: Optional[int]) -> str:
    """Basename label the old batch status used as its per-task key."""
    movie = session.get(Movie, movie_id) if movie_id is not None else None
    if movie is not None and (movie.filename or movie.path):
        return movie.filename or os.path.basename(movie.path)
    return f"movie {movie_id}"


# ---------------------------------------------------------------------------
# Per-movie item statuses (legacy StatusManager ``*_items`` dicts)
# ---------------------------------------------------------------------------

def optimize_item_status(session: Session, movie_id: int) -> Dict[str, Any]:
    """Legacy ``optimize_items[movie_id]`` shape backfilled from the job table."""
    job = _latest_job(session, JobType.OPTIMIZE, movie_id)
    if job is None:
        return {"is_running": False, "ok": False, "details": "Idle", "action": None}
    payload = job.payload or {}
    return {
        "is_running": job.state in JobState.ACTIVE,
        "ok": job.state == JobState.DONE,
        "details": _job_details(job),
        "action": payload.get("action"),
        "output_path": payload.get("output_path", ""),
        "overwritten": bool(payload.get("overwritten", False)),
    }

def faststart_item_status(session: Session, movie_id: int) -> Dict[str, Any]:
    """Legacy ``faststart_items[movie_id]`` shape backfilled from the job table."""
    job = _latest_job(session, JobType.FASTSTART, movie_id)
    if job is None:
        return {"is_running": False, "ok": False, "details": "Idle", "output_path": ""}
    payload = job.payload or {}
    return {
        "is_running": job.state in JobState.ACTIVE,
        "ok": job.state == JobState.DONE,
        "details": _job_details(job),
        "output_path": payload.get("output_path", "") if job.state == JobState.DONE else "",
        "overwrite": bool(payload.get("overwrite", True)),
    }

def thumbnail_item_status(session: Session, movie_id: int) -> Dict[str, Any]:
    """Legacy ``thumbnail_items[movie_id]`` shape backfilled from the job table."""
    job = _latest_job(session, JobType.THUMBNAIL, movie_id)
    if job is None:
        return {"is_running": False, "ok": False, "details": "Idle"}
    return {
        "is_running": job.state in JobState.ACTIVE,
        "ok": job.state == JobState.DONE,
        "details": _job_details(job),
    }


# ---------------------------------------------------------------------------
# Batch statuses (legacy OperationStatus.to_dict shapes)
# ---------------------------------------------------------------------------

def _current_batch_jobs(session: Session, job_type: str) -> List[Job]:
    """Jobs of the batch the legacy UI would be watching.

    Prefer the batch that still has active jobs (the one in progress); fall
    back to the most recently created batch so a finished run keeps reporting
    its completion summary, exactly like the old in-memory status did.
    """
    stmt_active = (
        select(Job.batch_id)
        .where(Job.type == job_type)
        .where(col(Job.batch_id).is_not(None))
        .where(col(Job.state).in_(JobState.ACTIVE))
        .order_by(col(Job.id).desc())
    )
    batch_id = session.exec(stmt_active).first()
    if batch_id is None:
        stmt_latest = (
            select(Job.batch_id)
            .where(Job.type == job_type)
            .where(col(Job.batch_id).is_not(None))
            .order_by(col(Job.id).desc())
        )
        batch_id = session.exec(stmt_latest).first()
    if batch_id is None:
        return []
    stmt = select(Job).where(Job.type == job_type).where(Job.batch_id == batch_id)
    return list(session.exec(stmt).all())

def _split_batch(jobs: List[Job]) -> Dict[str, List[Job]]:
    buckets: Dict[str, List[Job]] = {state: [] for state in (
        JobState.QUEUED, JobState.PROCESSING, JobState.DONE, JobState.FAILED, JobState.CANCELLED,
    )}
    for job in jobs:
        buckets.setdefault(job.state, []).append(job)
    return buckets

def _batch_counters(buckets: Dict[str, List[Job]]) -> Dict[str, int]:
    done = buckets[JobState.DONE]
    skipped_done = sum(1 for job in done if (job.detail or "") in _SKIP_DETAILS)
    return {
        "processed": len(done) - skipped_done,
        "skipped": skipped_done + len(buckets[JobState.CANCELLED]),
        "failed": len(buckets[JobState.FAILED]),
    }

def _batch_last_error(buckets: Dict[str, List[Job]]) -> str:
    failed = sorted(buckets[JobState.FAILED], key=lambda job: job.id or 0)
    if not failed:
        return ""
    last = failed[-1]
    return last.error or last.detail or ""

def _finished_details(counters: Dict[str, int], *, include_failed: bool, all_cancelled: bool) -> str:
    if all_cancelled:
        return "Stopped by user"
    if include_failed:
        return (
            f"Completed (processed {counters['processed']}, "
            f"skipped {counters['skipped']}, "
            f"failed {counters['failed']})"
        )
    return f"Completed (processed {counters['processed']}, skipped {counters['skipped']})"

def optimize_batch_status(session: Session) -> Dict[str, Any]:
    """Legacy ``optimize_batch`` OperationStatus shape from the job table."""
    status: Dict[str, Any] = {
        "is_running": False, "total": 0, "current": 0, "details": "Idle",
        "stop_requested": False, "processed": 0, "skipped": 0, "failed": 0,
        "action": None, "tasks": {}, "last_error": "",
    }
    jobs = _current_batch_jobs(session, JobType.OPTIMIZE)
    if not jobs:
        return status

    buckets = _split_batch(jobs)
    counters = _batch_counters(buckets)
    active = len(buckets[JobState.QUEUED]) + len(buckets[JobState.PROCESSING])
    terminal = len(jobs) - active

    tasks: Dict[str, str] = {}
    latest_line = ""
    for job in sorted(buckets[JobState.PROCESSING], key=lambda j: j.id or 0):
        label = _movie_label(session, job.movie_id)
        line = f"{label}: {job.detail}" if job.detail else f"{label}: Working..."
        tasks[label] = line
        latest_line = line

    status.update(counters)
    status.update({
        "is_running": active > 0,
        "total": len(jobs),
        "current": terminal,
        "tasks": tasks,
        "last_error": _batch_last_error(buckets),
        "action": next(
            (act for act in ((j.payload or {}).get("action") for j in buckets[JobState.PROCESSING]) if act),
            None,
        ),
    })
    if active > 0:
        status["details"] = latest_line or "Waiting for workers..."
    else:
        status["details"] = _finished_details(
            counters,
            include_failed=True,
            all_cancelled=len(buckets[JobState.CANCELLED]) == len(jobs),
        )
    return status

def faststart_batch_status(session: Session) -> Dict[str, Any]:
    """Legacy ``faststart_batch`` OperationStatus shape from the job table."""
    status: Dict[str, Any] = {
        "is_running": False, "total": 0, "current": 0, "details": "Idle",
        "stop_requested": False, "processed": 0, "skipped": 0, "last_error": "",
    }
    jobs = _current_batch_jobs(session, JobType.FASTSTART)
    if not jobs:
        return status

    buckets = _split_batch(jobs)
    counters = _batch_counters(buckets)
    active = len(buckets[JobState.QUEUED]) + len(buckets[JobState.PROCESSING])
    processing = sorted(buckets[JobState.PROCESSING], key=lambda j: j.id or 0)

    status.update({
        "is_running": active > 0,
        "total": len(jobs),
        "current": len(jobs) - active,
        "processed": counters["processed"],
        "skipped": counters["skipped"],
        "last_error": _batch_last_error(buckets),
    })
    if active > 0:
        if processing:
            label = _movie_label(session, processing[-1].movie_id)
            status["details"] = f"{label}: {processing[-1].detail}" if processing[-1].detail else f"Optimizing: {label}"
        else:
            status["details"] = "Waiting for workers..."
    else:
        status["details"] = _finished_details(
            counters,
            include_failed=False,
            all_cancelled=len(buckets[JobState.CANCELLED]) == len(jobs),
        )
    return status

def generation_status(session: Session) -> Dict[str, Any]:
    """Legacy thumbnail-``generation`` OperationStatus shape from the job table."""
    status: Dict[str, Any] = {
        "is_running": False, "total": 0, "current": 0,
        "details": "Idle", "stop_requested": False,
    }
    jobs = _current_batch_jobs(session, JobType.THUMBNAIL)
    if not jobs:
        return status

    buckets = _split_batch(jobs)
    active = len(buckets[JobState.QUEUED]) + len(buckets[JobState.PROCESSING])
    processing = sorted(buckets[JobState.PROCESSING], key=lambda j: j.id or 0)

    status.update({
        "is_running": active > 0,
        "total": len(jobs),
        # Old semantics: 1-based index of the item being worked on.
        "current": len(jobs) - len(buckets[JobState.QUEUED]),
    })
    if active > 0:
        status["details"] = (processing[-1].detail if processing and processing[-1].detail else "Processing...")
    elif len(buckets[JobState.CANCELLED]) == len(jobs):
        status["details"] = "Stopped by user"
    elif buckets[JobState.FAILED]:
        status["details"] = "Completed with errors"
    else:
        status["details"] = "Completed"
    return status


# ---------------------------------------------------------------------------
# Legacy stop == cancel
# ---------------------------------------------------------------------------

def cancel_batches(session: Session, job_type: str) -> int:
    """Cancel every active *batched* job of ``job_type``; returns count cancelled.

    Backs the legacy batch "stop" endpoints. Interactive single-movie jobs
    (``batch_id is None``) are left alone, matching the old behaviour where the
    batch stop flag did not touch single-movie tasks.
    """
    stmt = (
        select(Job.batch_id)
        .where(Job.type == job_type)
        .where(col(Job.batch_id).is_not(None))
        .where(col(Job.state).in_(JobState.ACTIVE))
        .distinct()
    )
    batch_ids = [b for b in session.exec(stmt).all() if b]
    return sum(cancel_batch(session, batch_id) for batch_id in batch_ids)
