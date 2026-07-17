"""
The persistent ``job`` table and its associated enums / constants.

State, type and resource-class values are stored as plain strings (kept in
sync with the constant classes below) so the table stays trivially inspectable
and forward-compatible — new job types can be added without a schema change.
``payload`` is an opaque JSON blob carrying per-job parameters (e.g. the
``movie_id`` is a first-class column but handler-specific flags live here).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import Column, Index
from sqlalchemy.types import JSON
from sqlmodel import Field, SQLModel


class JobState:
    """Lifecycle states for a job row."""

    QUEUED = "queued"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"

    #: States a job is in while it still occupies (or awaits) a resource slot.
    ACTIVE = (QUEUED, PROCESSING)
    #: Terminal states.
    TERMINAL = (DONE, FAILED, CANCELLED)


class JobType:
    """Kinds of work a job can represent (``sprite`` reserved for WP3)."""

    PROBE = "probe"
    THUMBNAIL = "thumbnail"
    OPTIMIZE = "optimize"
    FASTSTART = "faststart"
    SPRITE = "sprite"


class ResourceClass:
    """Resource pools a job competes for (design D2)."""

    GPU = "gpu"
    CPU_HEAVY = "cpu_heavy"
    LIGHT = "light"


class Priority:
    """Scheduling priority — lower runs first, ties broken by id (design D3)."""

    INTERACTIVE = 0
    IMPORT = 10
    BATCH = 20


#: Default resource class per job type. ``optimize`` targets the GPU pool (the
#: NVENC path); its CPU x264 fallback is an internal concern of the handler and
#: is addressed by WP3, so at the scheduling level optimize == GPU here.
#: ``sprite`` is a single decode pass like ``thumbnail`` (D10) — LIGHT pool, so
#: sheet generation never competes with transcodes for GPU slots.
_DEFAULT_RESOURCE_CLASS: Dict[str, str] = {
    JobType.PROBE: ResourceClass.LIGHT,
    JobType.THUMBNAIL: ResourceClass.LIGHT,
    JobType.FASTSTART: ResourceClass.LIGHT,
    JobType.OPTIMIZE: ResourceClass.GPU,
    JobType.SPRITE: ResourceClass.LIGHT,
}


def default_resource_class(job_type: str) -> str:
    """Return the default resource class for ``job_type`` (falls back to LIGHT)."""
    return _DEFAULT_RESOURCE_CLASS.get(job_type, ResourceClass.LIGHT)


class Job(SQLModel, table=True):
    """A unit of background work persisted in SQLite.

    The composite index ``(state, priority, id)`` backs the dispatcher's hot
    query — "the highest-priority queued job" — and the active-jobs / dedupe
    lookups, all of which filter on ``state`` first.
    """

    __table_args__ = (Index("ix_job_state_priority_id", "state", "priority", "id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    type: str = Field(index=True)
    movie_id: Optional[int] = Field(default=None, index=True)
    batch_id: Optional[str] = Field(default=None, index=True)
    priority: int = Field(default=Priority.BATCH)
    resource_class: str = Field(default=ResourceClass.LIGHT)
    state: str = Field(default=JobState.QUEUED)
    progress: float = Field(default=0.0)
    detail: str = Field(default="")
    error: str = Field(default="")
    payload: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    started_at: Optional[datetime] = Field(default=None)
    finished_at: Optional[datetime] = Field(default=None)
