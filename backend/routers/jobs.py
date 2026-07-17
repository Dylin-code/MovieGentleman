"""
Jobs router — the unified task API over the persistent job queue (T1.6).

Thin HTTP layer: every route delegates to :mod:`backend.jobs.queue` and wakes
the scheduler after mutations. The legacy per-feature status endpoints live on
in :mod:`backend.routers.movies` as a D11 compatibility layer over the same
job table; new frontend code should poll ``GET /jobs/active`` instead.
"""

import logging
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from backend.database import get_session
from backend.jobs.models import Job, JobType, Priority
from backend.jobs.queue import (
    cancel_batch,
    cancel_job,
    enqueue,
    enqueue_batch,
    get_active_jobs,
    get_batch_summary,
    get_jobs_for_movie,
)
from backend.jobs.scheduler import notify_scheduler
from backend.schemas import JobCreate

router = APIRouter(tags=["jobs"])
logger = logging.getLogger("moviegentleman.jobs")

_KNOWN_JOB_TYPES = {
    JobType.PROBE, JobType.THUMBNAIL, JobType.OPTIMIZE, JobType.FASTSTART, JobType.SPRITE,
}


def job_to_dict(job: Job) -> Dict[str, Any]:
    """Serialise a job row for API responses (payload stays internal)."""
    return {
        "id": job.id,
        "type": job.type,
        "movie_id": job.movie_id,
        "batch_id": job.batch_id,
        "priority": job.priority,
        "resource_class": job.resource_class,
        "state": job.state,
        "progress": job.progress,
        "detail": job.detail,
        "error": job.error,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


@router.post("/jobs")
def create_job(body: JobCreate, session: Session = Depends(get_session)):
    """Generic enqueue: one job for ``movie_id`` or a batch for ``movie_ids``."""
    if body.type not in _KNOWN_JOB_TYPES:
        raise HTTPException(status_code=400, detail=f"Unknown job type: {body.type!r}")
    if body.movie_id is not None and body.movie_ids:
        raise HTTPException(status_code=400, detail="Provide movie_id or movie_ids, not both")
    priority = body.priority if body.priority is not None else Priority.BATCH

    if body.movie_ids:
        jobs = enqueue_batch(
            session, body.type, body.movie_ids, priority=priority, payload=body.payload
        )
        notify_scheduler()
        return {
            "ok": True,
            "batch_id": jobs[0].batch_id if jobs else None,
            "count": len(jobs),
            "jobs": [job_to_dict(job) for job in jobs],
        }

    job = enqueue(
        session, body.type, movie_id=body.movie_id, priority=priority, payload=body.payload
    )
    notify_scheduler()
    return {"ok": True, "job": job_to_dict(job), "job_id": job.id}


@router.get("/jobs/active")
def read_active_jobs(session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    """All queued/processing jobs in dispatch order — the single polling target."""
    return [job_to_dict(job) for job in get_active_jobs(session)]


@router.get("/movies/{movie_id}/jobs")
def read_movie_jobs(movie_id: int, session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    """Every job (any state) for one movie, newest first."""
    return [job_to_dict(job) for job in get_jobs_for_movie(session, movie_id)]


@router.post("/jobs/cancel-batch/{batch_id}")
def cancel_batch_endpoint(batch_id: str, session: Session = Depends(get_session)):
    """Cancel every non-terminal job in a batch."""
    cancelled = cancel_batch(session, batch_id)
    return {"ok": True, "cancelled": cancelled, "summary": get_batch_summary(session, batch_id)}


@router.post("/jobs/{job_id}/cancel")
def cancel_job_endpoint(job_id: int, session: Session = Depends(get_session)):
    """Cancel one job (queued → cancelled; processing → cancelled + terminate)."""
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    cancelled = cancel_job(session, job_id)
    session.refresh(job)
    return {"ok": cancelled, "job": job_to_dict(job)}
