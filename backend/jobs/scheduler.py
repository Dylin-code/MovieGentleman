"""
The in-process job scheduler: one dispatcher thread + N worker threads.

Responsibilities (design D2, D3, D5, D6):

* **Priority dispatch** — a single dispatcher thread repeatedly picks the
  highest-priority queued job (``ORDER BY priority, id``) whose resource pool
  has a free slot, marks it ``processing`` and hands it to a worker thread.
* **Resource pools** — three logical pools (``gpu`` / ``cpu_heavy`` /
  ``light``) each with a live-resizable capacity; the GPU pool size mirrors
  ``AppConfig.optimize_max_workers`` and can be resized while running.
* **Cancellation** — a worker checks the row's state before and after running
  the handler; a cancel of a *running* job terminates its child process (via
  the shared process registry keyed by job id).
* **Start-up recovery** — any row left ``processing`` from a previous run is
  reset to ``queued`` (handlers are idempotent, design D6).
* **Graceful shutdown** — the dispatcher stops, every tracked child process is
  terminated and in-flight rows are *left* ``processing`` so the next start
  recovers them.

DB access is always via short-lived sessions opened on the worker/dispatcher
thread (WAL + busy_timeout make this safe), never a long-held session.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Set

from sqlalchemy import update
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from backend.jobs.context import JobContext, JobExecutionError, JobRequeue
from backend.jobs.models import Job, JobState, ResourceClass
from backend.media.runner import ProcessRegistry, registry as default_registry

logger = logging.getLogger("moviegentleman.scheduler")

#: A handler takes a :class:`JobContext` and returns ``None`` on success or
#: raises :class:`JobExecutionError` on a business failure.
Handler = Callable[[JobContext], None]

DEFAULT_GPU_CAPACITY = 2
DEFAULT_CPU_HEAVY_CAPACITY = 1
DEFAULT_LIGHT_CAPACITY = 2
DEFAULT_POLL_INTERVAL = 0.5

#: Backoff after an unexpected dispatch-loop iteration error before retrying, so
#: a persistently-failing iteration cannot spin the CPU nor kill the dispatcher.
DISPATCH_ERROR_BACKOFF = 0.5
#: Guarded finalize retries on a transient SQLite lock (OperationalError).
FINALIZE_MAX_ATTEMPTS = 3
FINALIZE_RETRY_INTERVAL = 0.2


class JobScheduler:
    """Dispatcher + worker pool over the persistent ``job`` table."""

    def __init__(
        self,
        engine: Any,
        handlers: Dict[str, Handler],
        *,
        registry: Optional[ProcessRegistry] = None,
        gpu_capacity: int = DEFAULT_GPU_CAPACITY,
        cpu_heavy_capacity: int = DEFAULT_CPU_HEAVY_CAPACITY,
        light_capacity: int = DEFAULT_LIGHT_CAPACITY,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
    ) -> None:
        self._engine = engine
        self._handlers = dict(handlers)
        self._registry = registry or default_registry
        self._poll_interval = poll_interval

        self._capacity: Dict[str, int] = {
            ResourceClass.GPU: max(0, int(gpu_capacity)),
            ResourceClass.CPU_HEAVY: max(0, int(cpu_heavy_capacity)),
            ResourceClass.LIGHT: max(0, int(light_capacity)),
        }
        self._in_use: Dict[str, int] = {cls: 0 for cls in self._capacity}

        self._cond = threading.Condition()
        self._stop_event = threading.Event()
        self._stopping = False
        self._dispatcher: Optional[threading.Thread] = None
        self._workers: Set[threading.Thread] = set()

    # -- lifecycle ------------------------------------------------------

    def start(self) -> None:
        """Recover orphaned jobs and launch the dispatcher thread."""
        if self._dispatcher is not None and self._dispatcher.is_alive():
            return
        self.recover()
        self._stop_event.clear()
        self._stopping = False
        self._dispatcher = threading.Thread(
            target=self._dispatch_loop, name="job-dispatcher", daemon=True
        )
        self._dispatcher.start()
        logger.info("event=scheduler.start capacity=%s", self._capacity)

    def stop(self, join_timeout: float = 5.0) -> None:
        """Stop dispatching, terminate all child processes, leave rows as-is.

        In-flight jobs stay ``processing`` on purpose so :meth:`recover` picks
        them up next start (design D6).
        """
        self._stopping = True
        self._stop_event.set()
        with self._cond:
            self._cond.notify_all()
        self._registry.terminate_all()

        dispatcher = self._dispatcher
        if dispatcher is not None:
            dispatcher.join(timeout=join_timeout)
        for worker in list(self._workers):
            worker.join(timeout=join_timeout)
        self._dispatcher = None
        logger.info("event=scheduler.stop")

    def recover(self) -> int:
        """Reset every ``processing`` row back to ``queued``; return the count."""
        with Session(self._engine) as session:
            stmt = select(Job).where(Job.state == JobState.PROCESSING)
            jobs = session.exec(stmt).all()
            for job in jobs:
                job.state = JobState.QUEUED
                job.started_at = None
                session.add(job)
            if jobs:
                session.commit()
            count = len(jobs)
        if count:
            logger.info("event=scheduler.recover requeued=%d", count)
        return count

    def wake(self) -> None:
        """Nudge the dispatcher to re-scan (call after enqueueing new work)."""
        with self._cond:
            self._cond.notify_all()

    # -- capacity / introspection --------------------------------------

    def set_pool_capacity(self, resource_class: str, capacity: int) -> None:
        """Live-resize a pool; a grow wakes the dispatcher to fill new slots."""
        with self._cond:
            self._capacity[resource_class] = max(0, int(capacity))
            self._cond.notify_all()
        logger.info(
            "event=scheduler.resize class=%s capacity=%d", resource_class, self._capacity[resource_class]
        )

    def get_pool_capacity(self, resource_class: str) -> int:
        with self._cond:
            return self._capacity[resource_class]

    def get_in_use(self, resource_class: str) -> int:
        with self._cond:
            return self._in_use[resource_class]

    # -- dispatch loop --------------------------------------------------

    def _dispatch_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if self._try_dispatch_one():
                    continue  # try to fill more free slots immediately
            except Exception:  # noqa: BLE001 — one bad iteration must never kill the dispatcher
                logger.exception("event=scheduler.dispatch_error")
                # Wait on the stop event so shutdown stays responsive during backoff.
                self._stop_event.wait(timeout=DISPATCH_ERROR_BACKOFF)
                continue
            with self._cond:
                if self._stop_event.is_set():
                    break
                self._cond.wait(timeout=self._poll_interval)

    def _free_classes(self) -> Set[str]:
        with self._cond:
            return {cls for cls, cap in self._capacity.items() if self._in_use[cls] < cap}

    def _try_dispatch_one(self) -> bool:
        """Claim and launch at most one job. Returns ``True`` if one started."""
        free = self._free_classes()
        if not free:
            return False

        with Session(self._engine) as session:
            stmt = (
                select(Job)
                .where(Job.state == JobState.QUEUED)
                .order_by(col(Job.priority), col(Job.id))
            )
            # Materialise before any commit so the result cursor stays valid.
            for job in session.exec(stmt).all():
                resource_class = job.resource_class
                if resource_class not in free:
                    continue
                if not self._claim(resource_class):
                    # A slot was taken since we snapshotted; refresh and retry.
                    free = self._free_classes()
                    if resource_class not in free or not self._claim(resource_class):
                        continue
                # Capture fields before the claiming UPDATE commits/expires them.
                spec = (job.id, job.type, job.movie_id, dict(job.payload or {}), resource_class)
                if not self._mark_processing(session, job.id):
                    self._release(resource_class)
                    continue
                self._launch_worker(*spec)
                return True
        return False

    def _claim(self, resource_class: str) -> bool:
        with self._cond:
            if self._stop_event.is_set():
                return False
            if self._in_use[resource_class] < self._capacity[resource_class]:
                self._in_use[resource_class] += 1
                return True
            return False

    def _release(self, resource_class: str) -> None:
        with self._cond:
            if self._in_use[resource_class] > 0:
                self._in_use[resource_class] -= 1
            self._cond.notify_all()

    def _mark_processing(self, session: Session, job_id: int) -> bool:
        """Atomically claim a queued job with a guarded UPDATE (compare-and-set).

        A Core ``UPDATE ... WHERE id=:id AND state='queued'`` is used instead of
        an ORM re-read: ``session.get`` returns the identity-map-cached row and
        would miss a cancel committed by another connection after our SELECT.
        The DML hits the database directly, so ``rowcount == 1`` proves *this*
        call won the queued→processing transition; ``0`` means the row was
        cancelled (or claimed elsewhere) and the caller must not run it.
        """
        result = session.execute(
            update(Job)
            .where(Job.id == job_id)
            .where(Job.state == JobState.QUEUED)
            .values(state=JobState.PROCESSING, started_at=datetime.now(timezone.utc))
            .execution_options(synchronize_session=False)
        )
        session.commit()
        return result.rowcount == 1

    def _launch_worker(
        self,
        job_id: int,
        job_type: str,
        movie_id: Optional[int],
        payload: Dict[str, Any],
        resource_class: str,
    ) -> None:
        worker = threading.Thread(
            target=self._run_worker,
            args=(job_id, job_type, movie_id, payload, resource_class),
            name=f"job-worker-{job_id}",
            daemon=True,
        )
        self._workers.add(worker)
        worker.start()

    # -- worker ---------------------------------------------------------

    def _run_worker(
        self,
        job_id: int,
        job_type: str,
        movie_id: Optional[int],
        payload: Dict[str, Any],
        resource_class: str,
    ) -> None:
        try:
            try:
                self._execute(job_id, job_type, movie_id, payload)
            finally:
                # Always give the slot back and drop bookkeeping, even on crash.
                self._release(resource_class)
                self._workers.discard(threading.current_thread())
                self._registry.unregister(str(job_id))
        except Exception:  # noqa: BLE001 — a dying worker must leave a trace, not vanish silently
            logger.exception(
                "event=scheduler.worker_error job_id=%s type=%s", job_id, job_type
            )

    def _execute(
        self,
        job_id: int,
        job_type: str,
        movie_id: Optional[int],
        payload: Dict[str, Any],
    ) -> None:
        handler = self._handlers.get(job_type)
        if handler is None:
            self._finalize_failure(job_id, f"no handler registered for type {job_type!r}")
            return

        # Skip if cancelled between dispatch and execution.
        with Session(self._engine) as session:
            job = session.get(Job, job_id)
            if job is None or job.state != JobState.PROCESSING:
                return

        ctx = JobContext(
            engine=self._engine,
            job_id=job_id,
            job_type=job_type,
            movie_id=movie_id,
            payload=payload,
            registry=self._registry,
        )
        try:
            handler(ctx)
        except JobRequeue as exc:
            # Neither success nor failure: return the row to the queue in a
            # different pool (F1). No terminal state is written.
            self._requeue(job_id, exc.new_resource_class, exc.payload_updates)
            return
        except JobExecutionError as exc:
            self._finalize_failure(job_id, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 — record unexpected failures too
            logger.exception("event=job.error job_id=%s type=%s", job_id, job_type)
            self._finalize_failure(job_id, f"unexpected error: {exc}")
            return
        self._finalize_success(job_id)

    def _finalize_success(self, job_id: int) -> None:
        if self._stopping:
            return  # leave processing for recovery
        self._finalize(
            job_id,
            {
                "state": JobState.DONE,
                "progress": 100.0,
                "finished_at": datetime.now(timezone.utc),
            },
        )

    def _finalize_failure(self, job_id: int, detail: str) -> None:
        if self._stopping:
            return  # leave processing for recovery
        self._finalize(
            job_id,
            {
                "state": JobState.FAILED,
                "error": detail,
                "detail": detail,
                "finished_at": datetime.now(timezone.utc),
            },
        )

    def _finalize(self, job_id: int, values: Dict[str, Any]) -> None:
        """Write a terminal state, but only over a still-``processing`` row.

        The guarded ``WHERE state='processing'`` means a concurrent cancel is
        never clobbered: it flips the row to ``cancelled`` first, our UPDATE then
        matches 0 rows and we leave it alone (design D5). A transient
        ``OperationalError`` (SQLite lock) is retried a few times so a lock blip
        cannot kill the worker; giving up is logged, never raised.
        """
        for attempt in range(1, FINALIZE_MAX_ATTEMPTS + 1):
            try:
                with Session(self._engine) as session:
                    result = session.execute(
                        update(Job)
                        .where(Job.id == job_id)
                        .where(Job.state == JobState.PROCESSING)
                        .values(**values)
                        .execution_options(synchronize_session=False)
                    )
                    session.commit()
                if result.rowcount == 0:
                    logger.info(
                        "event=scheduler.finalize_skipped job_id=%s state=%s reason=not_processing",
                        job_id, values.get("state"),
                    )
                return
            except OperationalError:
                if attempt >= FINALIZE_MAX_ATTEMPTS:
                    logger.exception(
                        "event=scheduler.finalize_giveup job_id=%s state=%s attempts=%d",
                        job_id, values.get("state"), attempt,
                    )
                    return
                logger.warning(
                    "event=scheduler.finalize_retry job_id=%s attempt=%d", job_id, attempt
                )
                # Responsive to shutdown while backing off between retries.
                self._stop_event.wait(timeout=FINALIZE_RETRY_INTERVAL)

    def _requeue(
        self, job_id: int, new_resource_class: str, payload_updates: Dict[str, Any]
    ) -> None:
        """Return a still-``processing`` job to ``queued`` in a different pool (F1).

        Neither success nor failure: an x264 fallback that would otherwise occupy
        a scarce GPU slot is handed back to the dispatcher to run in the
        ``CPU_HEAVY`` pool. The guarded ``WHERE state='processing'`` mirrors
        :meth:`_finalize` — a concurrent cancel is never revived: it flips the row
        to ``cancelled`` first, our UPDATE then matches 0 rows and we leave it
        alone (design D5). On a win the payload is merged with ``payload_updates``
        (so ``force_x264`` sticks and the ladder cannot loop), the resource class
        is switched and ``started_at`` cleared, then the dispatcher is nudged. The
        worker's own ``finally`` releases the *original* pool's slot. A transient
        SQLite lock is retried like the finalize path; giving up is logged.
        """
        if self._stopping:
            return  # leave processing for recovery (mirrors _finalize)
        for attempt in range(1, FINALIZE_MAX_ATTEMPTS + 1):
            try:
                with Session(self._engine) as session:
                    job = session.get(Job, job_id)
                    if job is None:
                        return
                    merged = {**(job.payload or {}), **(payload_updates or {})}
                    result = session.execute(
                        update(Job)
                        .where(Job.id == job_id)
                        .where(Job.state == JobState.PROCESSING)
                        .values(
                            state=JobState.QUEUED,
                            resource_class=new_resource_class,
                            payload=merged,
                            started_at=None,
                            detail="Requeued for CPU x264",
                        )
                        .execution_options(synchronize_session=False)
                    )
                    session.commit()
                if result.rowcount == 0:
                    logger.info(
                        "event=scheduler.requeue_skipped job_id=%s reason=not_processing", job_id
                    )
                else:
                    logger.info(
                        "event=scheduler.requeue job_id=%s class=%s", job_id, new_resource_class
                    )
                    self.wake()
                return
            except OperationalError:
                if attempt >= FINALIZE_MAX_ATTEMPTS:
                    logger.exception(
                        "event=scheduler.requeue_giveup job_id=%s attempts=%d", job_id, attempt
                    )
                    return
                logger.warning(
                    "event=scheduler.requeue_retry job_id=%s attempt=%d", job_id, attempt
                )
                self._stop_event.wait(timeout=FINALIZE_RETRY_INTERVAL)


# ---------------------------------------------------------------------------
# Production singleton
# ---------------------------------------------------------------------------

_scheduler: Optional[JobScheduler] = None
_scheduler_lock = threading.Lock()


def _initial_gpu_capacity() -> int:
    """Read ``AppConfig.optimize_max_workers`` for the initial GPU pool size."""
    from backend.database import engine
    from backend.models import AppConfig

    try:
        with Session(engine) as session:
            config = session.get(AppConfig, 1)
            if config and config.optimize_max_workers:
                return max(1, min(8, int(config.optimize_max_workers)))
    except Exception:  # noqa: BLE001 — fall back to default if config unavailable
        pass
    return DEFAULT_GPU_CAPACITY


def get_scheduler() -> JobScheduler:
    """Return the lazily-created production scheduler bound to the real engine."""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is None:
            from backend.database import engine
            from backend.jobs.handlers import default_handlers

            _scheduler = JobScheduler(
                engine,
                default_handlers(),
                gpu_capacity=_initial_gpu_capacity(),
            )
        return _scheduler


def notify_scheduler() -> None:
    """Wake the running scheduler if one exists (no-op otherwise).

    Callers (routers) use this after enqueueing so a newly-queued job is picked
    up immediately rather than on the next poll. It never *creates* the
    singleton, so it is inert in the test environment where no scheduler runs.
    """
    scheduler = _scheduler
    if scheduler is not None:
        scheduler.wake()


def resize_gpu_pool(capacity: int) -> None:
    """Live-resize the GPU pool on the running scheduler if one exists."""
    scheduler = _scheduler
    if scheduler is not None:
        scheduler.set_pool_capacity(ResourceClass.GPU, capacity)
