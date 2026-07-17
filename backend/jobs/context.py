"""
The runtime context handed to a job handler, plus the failure signal.

A handler receives a :class:`JobContext` giving it everything it needs to do
its work and report back *without* knowing about the scheduler internals:

* ``job_id`` — used as the process-registry key so a cancel can terminate the
  handler's ffmpeg child (design D5);
* ``registry`` — the :class:`~backend.media.runner.ProcessRegistry` the handler
  should register its subprocess with;
* ``payload`` / ``movie_id`` — the job parameters;
* :meth:`update` — a short-transaction write of progress/detail back to the row;
* :meth:`is_cancelled` — a cooperative check the handler can poll.

A handler signals a business-level failure by raising
:class:`JobExecutionError` (which the worker records as ``error``); any other
exception is treated the same way but flagged as unexpected.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from sqlmodel import Session

from backend.jobs.models import Job, JobState
from backend.media.runner import ProcessRegistry, registry as default_registry


class JobExecutionError(Exception):
    """Raised by a handler to mark the job failed with a human-readable detail."""


class JobRequeue(Exception):
    """Raised by a handler to requeue the job into a *different* resource pool.

    Unlike :class:`JobExecutionError` this is neither success nor failure: the
    scheduler flips the still-``processing`` row back to ``queued``, applies
    ``new_resource_class``, merges ``payload_updates`` into the payload and
    notifies the dispatcher (a row cancelled meanwhile is left untouched by the
    guarded UPDATE). The optimize / faststart handlers use it to move an
    exhausted-NVENC x264 fallback out of the GPU pool into ``CPU_HEAVY`` (F1)
    instead of occupying a scarce GPU slot with a CPU-bound software encode.
    """

    def __init__(
        self,
        new_resource_class: str,
        payload_updates: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(f"requeue -> {new_resource_class}")
        self.new_resource_class = new_resource_class
        self.payload_updates: Dict[str, Any] = dict(payload_updates or {})


@dataclass
class JobContext:
    """Everything a handler needs; created fresh by the worker per job."""

    engine: Any
    job_id: int
    job_type: str
    movie_id: Optional[int]
    payload: Dict[str, Any]
    registry: ProcessRegistry = field(default_factory=lambda: default_registry)

    # -- reporting ------------------------------------------------------

    def update(
        self,
        detail: Optional[str] = None,
        progress: Optional[float] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persist a progress/detail update in its own short transaction.

        ``extra`` keys are merged into the job's ``payload`` JSON — handlers use
        this to surface legacy status fields (``action``, ``output_path``,
        ``overwritten``) that the D11 compatibility layer reads back.
        """
        with Session(self.engine) as session:
            job = session.get(Job, self.job_id)
            if job is None:
                return
            if detail is not None:
                job.detail = detail
            if progress is not None:
                job.progress = float(progress)
            if extra:
                # Reassign (not mutate) so the JSON column change is detected.
                job.payload = {**(job.payload or {}), **extra}
            session.add(job)
            session.commit()

    def status_callback(self, detail: str, action: Optional[str] = None) -> None:
        """Adapter matching the legacy ``(details, action)`` callback shape.

        A non-``None`` action is persisted into the payload so the legacy
        ``optimize-status`` shape can report it; ``None`` never clears a
        previously recorded action (mirrors the old in-memory dict behaviour).
        """
        self.update(detail=detail, extra={"action": action} if action is not None else None)

    # -- cooperative cancellation --------------------------------------

    def is_cancelled(self) -> bool:
        """Return ``True`` if the job row has been marked cancelled."""
        with Session(self.engine) as session:
            job = session.get(Job, self.job_id)
            return bool(job is not None and job.state == JobState.CANCELLED)
