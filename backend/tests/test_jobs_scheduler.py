"""
Tests for the JobScheduler: priority dispatch, resource-pool limits,
cancellation (incl. child-process terminate), start-up recovery and live
resize.

A file-backed SQLite engine (WAL + busy_timeout) is used so the dispatcher and
worker threads each get their own connection, mirroring production — an
in-memory StaticPool would serialise every thread onto one connection.
"""

import threading
import time
from datetime import datetime, timezone

import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

import backend.jobs.models  # noqa: F401 — register the Job table
from backend.jobs import queue
from backend.jobs.context import JobExecutionError, JobRequeue
from backend.jobs.models import Job, JobState, JobType, Priority, ResourceClass
from backend.jobs.scheduler import JobScheduler
from backend.media.runner import ProcessHandle, ProcessRegistry


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

@pytest.fixture()
def engine(tmp_path):
    eng = create_engine(
        f"sqlite:///{tmp_path / 'jobs.db'}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    SQLModel.metadata.create_all(eng)
    return eng


def wait_until(pred, timeout=5.0, interval=0.01):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(interval)
    return pred()


def state_of(engine, job_id):
    with Session(engine) as s:
        job = s.get(Job, job_id)
        return job.state if job else None


class _FakeProc:
    """A stand-in ffmpeg child; ``terminate`` releases the blocking handler."""

    def __init__(self):
        self.terminated = threading.Event()
        self._alive = True

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self._alive = False
        self.terminated.set()

    def kill(self):
        self.terminate()


class _Ctrl:
    """Shared coordination state for the blocking test handlers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.order = []
        self.release = threading.Event()


def _blocking_handler(ctrl: _Ctrl):
    def handler(ctx):
        with ctrl.lock:
            ctrl.active += 1
            ctrl.max_active = max(ctrl.max_active, ctrl.active)
            ctrl.order.append(ctx.job_id)
        try:
            ctrl.release.wait(timeout=5)
        finally:
            with ctrl.lock:
                ctrl.active -= 1

    return handler


# ---------------------------------------------------------------------------
# Basic execution
# ---------------------------------------------------------------------------

def test_scheduler_runs_and_marks_done(engine):
    ran = []
    handlers = {"noop": lambda ctx: ran.append(ctx.job_id)}
    sched = JobScheduler(engine, handlers, registry=ProcessRegistry(), light_capacity=2)
    with Session(engine) as s:
        job = queue.enqueue(s, "noop", movie_id=1, resource_class=ResourceClass.LIGHT)
    try:
        sched.start()
        assert wait_until(lambda: state_of(engine, job.id) == JobState.DONE)
    finally:
        sched.stop()
    assert ran == [job.id]


def test_handler_failure_marks_failed_with_error(engine):
    def boom(ctx):
        raise JobExecutionError("boom detail")

    sched = JobScheduler(engine, {"x": boom}, registry=ProcessRegistry())
    with Session(engine) as s:
        job = queue.enqueue(s, "x", movie_id=1, resource_class=ResourceClass.LIGHT)
    try:
        sched.start()
        assert wait_until(lambda: state_of(engine, job.id) == JobState.FAILED)
    finally:
        sched.stop()
    with Session(engine) as s:
        assert "boom detail" in s.get(Job, job.id).error


def test_missing_handler_marks_failed(engine):
    sched = JobScheduler(engine, {}, registry=ProcessRegistry())
    with Session(engine) as s:
        job = queue.enqueue(s, "unknown", movie_id=1, resource_class=ResourceClass.LIGHT)
    try:
        sched.start()
        assert wait_until(lambda: state_of(engine, job.id) == JobState.FAILED)
    finally:
        sched.stop()


# ---------------------------------------------------------------------------
# Priority ordering (D3)
# ---------------------------------------------------------------------------

def test_dispatch_follows_priority_then_id(engine):
    ctrl = _Ctrl()
    ctrl.release.set()  # let each handler finish immediately, recording order
    sched = JobScheduler(
        engine, {"rec": _blocking_handler(ctrl)}, registry=ProcessRegistry(), light_capacity=1
    )
    with Session(engine) as s:
        low = queue.enqueue(s, "rec", movie_id=1, priority=Priority.BATCH, resource_class=ResourceClass.LIGHT)
        high = queue.enqueue(s, "rec", movie_id=2, priority=Priority.INTERACTIVE, resource_class=ResourceClass.LIGHT)
        mid = queue.enqueue(s, "rec", movie_id=3, priority=Priority.IMPORT, resource_class=ResourceClass.LIGHT)
        another_high = queue.enqueue(s, "rec", movie_id=4, priority=Priority.INTERACTIVE, resource_class=ResourceClass.LIGHT)
        expected = [high.id, another_high.id, mid.id, low.id]
    try:
        sched.start()
        assert wait_until(lambda: len(ctrl.order) == 4)
    finally:
        sched.stop()
    # INTERACTIVE first (ties by id), then IMPORT, then BATCH.
    assert ctrl.order == expected


# ---------------------------------------------------------------------------
# Resource-pool limits (D2)
# ---------------------------------------------------------------------------

def test_gpu_pool_caps_concurrency(engine):
    ctrl = _Ctrl()
    sched = JobScheduler(
        engine, {"block": _blocking_handler(ctrl)}, registry=ProcessRegistry(), gpu_capacity=2
    )
    with Session(engine) as s:
        for movie_id in range(5):
            queue.enqueue(s, "block", movie_id=movie_id, resource_class=ResourceClass.GPU)
    try:
        sched.start()
        assert wait_until(lambda: ctrl.active == 2)
        time.sleep(0.15)  # give any (incorrect) extra dispatch a chance to happen
        with ctrl.lock:
            assert ctrl.active == 2
            assert ctrl.max_active == 2
        assert sched.get_in_use(ResourceClass.GPU) == 2
        ctrl.release.set()
        assert wait_until(lambda: ctrl.max_active == 2 and ctrl.active == 0)
    finally:
        ctrl.release.set()
        sched.stop()
    assert ctrl.max_active == 2


def test_pools_are_independent(engine):
    ctrl = _Ctrl()
    sched = JobScheduler(
        engine,
        {"block": _blocking_handler(ctrl)},
        registry=ProcessRegistry(),
        gpu_capacity=1,
        light_capacity=1,
    )
    with Session(engine) as s:
        queue.enqueue(s, "block", movie_id=1, resource_class=ResourceClass.GPU)
        queue.enqueue(s, "block", movie_id=2, resource_class=ResourceClass.LIGHT)
    try:
        sched.start()
        # One GPU + one LIGHT should run concurrently despite each pool being size 1.
        assert wait_until(lambda: ctrl.active == 2)
    finally:
        ctrl.release.set()
        sched.stop()


# ---------------------------------------------------------------------------
# Cancellation (D5)
# ---------------------------------------------------------------------------

def test_cancel_processing_terminates_child_and_stays_cancelled(engine):
    reg = ProcessRegistry()
    started = threading.Event()
    fake = _FakeProc()

    def handler(ctx):
        ctx.registry.register(ProcessHandle(id=str(ctx.job_id), process=fake, cmd=["ffmpeg"]))
        started.set()
        fake.terminated.wait(timeout=5)
        raise JobExecutionError("ffmpeg terminated")

    sched = JobScheduler(engine, {"long": handler}, registry=reg, gpu_capacity=1)
    with Session(engine) as s:
        job = queue.enqueue(s, "long", movie_id=1, resource_class=ResourceClass.GPU)
    try:
        sched.start()
        assert started.wait(timeout=5)
        with Session(engine) as s:
            assert queue.cancel_job(s, job.id, registry=reg) is True
        assert wait_until(lambda: state_of(engine, job.id) in JobState.TERMINAL)
    finally:
        fake.terminate()
        sched.stop()
    assert fake.terminated.is_set()
    # The worker's failure must NOT override the cancelled state.
    assert state_of(engine, job.id) == JobState.CANCELLED


def test_cancel_queued_job_never_runs(engine):
    ran = []
    ctrl = _Ctrl()
    sched = JobScheduler(
        engine,
        {"block": _blocking_handler(ctrl), "rec": lambda ctx: ran.append(ctx.job_id)},
        registry=ProcessRegistry(),
        gpu_capacity=1,
    )
    with Session(engine) as s:
        # Occupy the single GPU slot so the second job stays queued.
        blocker = queue.enqueue(s, "block", movie_id=1, resource_class=ResourceClass.GPU)
        queued = queue.enqueue(s, "rec", movie_id=2, resource_class=ResourceClass.GPU)
        blocker_id, queued_id = blocker.id, queued.id
    try:
        sched.start()
        assert wait_until(lambda: state_of(engine, blocker_id) == JobState.PROCESSING)
        with Session(engine) as s:
            assert queue.cancel_job(s, queued_id) is True
        ctrl.release.set()
        assert wait_until(lambda: state_of(engine, blocker_id) == JobState.DONE)
    finally:
        ctrl.release.set()
        sched.stop()
    assert queued_id not in ran
    assert state_of(engine, queued_id) == JobState.CANCELLED


# ---------------------------------------------------------------------------
# Start-up recovery (D6)
# ---------------------------------------------------------------------------

def test_recover_requeues_orphaned_processing_jobs(engine):
    with Session(engine) as s:
        job = queue.enqueue(s, JobType.OPTIMIZE, movie_id=1)
        job.state = JobState.PROCESSING
        job.started_at = datetime.now(timezone.utc)
        s.add(job)
        s.commit()
        job_id = job.id

    sched = JobScheduler(engine, {}, registry=ProcessRegistry())
    assert sched.recover() == 1
    assert state_of(engine, job_id) == JobState.QUEUED


def test_start_recovers_then_runs(engine):
    ran = []
    with Session(engine) as s:
        job = queue.enqueue(s, "noop", movie_id=1, resource_class=ResourceClass.LIGHT)
        job.state = JobState.PROCESSING
        s.add(job)
        s.commit()
        job_id = job.id

    sched = JobScheduler(engine, {"noop": lambda ctx: ran.append(ctx.job_id)}, registry=ProcessRegistry())
    try:
        sched.start()  # recover() flips it back to queued, then it runs
        assert wait_until(lambda: state_of(engine, job_id) == JobState.DONE)
    finally:
        sched.stop()
    assert ran == [job_id]


def test_stop_leaves_inflight_job_processing(engine):
    ctrl = _Ctrl()  # release never set → handler stays blocked
    sched = JobScheduler(engine, {"block": _blocking_handler(ctrl)}, registry=ProcessRegistry(), gpu_capacity=1)
    with Session(engine) as s:
        job = queue.enqueue(s, "block", movie_id=1, resource_class=ResourceClass.GPU)
    try:
        sched.start()
        assert wait_until(lambda: ctrl.active == 1)
        sched.stop(join_timeout=0.3)
        # In-flight job is intentionally left processing for next-start recovery.
        assert state_of(engine, job.id) == JobState.PROCESSING
    finally:
        ctrl.release.set()


# ---------------------------------------------------------------------------
# Live resize
# ---------------------------------------------------------------------------

def test_live_resize_grows_concurrency(engine):
    ctrl = _Ctrl()
    sched = JobScheduler(engine, {"block": _blocking_handler(ctrl)}, registry=ProcessRegistry(), gpu_capacity=1)
    with Session(engine) as s:
        for movie_id in range(3):
            queue.enqueue(s, "block", movie_id=movie_id, resource_class=ResourceClass.GPU)
    try:
        sched.start()
        assert wait_until(lambda: ctrl.active == 1)
        time.sleep(0.1)
        with ctrl.lock:
            assert ctrl.active == 1  # capped at 1 before resize
        sched.set_pool_capacity(ResourceClass.GPU, 2)
        assert wait_until(lambda: ctrl.active == 2)
    finally:
        ctrl.release.set()
        sched.stop()
    assert ctrl.max_active == 2


# ---------------------------------------------------------------------------
# Concurrency hardening: CAS claim, finalize guard, dispatcher resilience
# ---------------------------------------------------------------------------

def test_mark_processing_loses_race_to_cancel(engine):
    """CAS claim: a cancel committed after the dispatcher's SELECT must win.

    Reproduces the identity-map bug: the dispatcher SELECTs the queued row into
    its session (populating the identity map), a concurrent cancel then commits
    on another connection. The old ``session.get`` re-read returned the cached
    queued row and wrongly claimed it; the guarded UPDATE sees ``state`` is no
    longer ``queued`` (rowcount 0) and refuses, leaving the job cancelled.
    """
    sched = JobScheduler(engine, {}, registry=ProcessRegistry())
    with Session(engine) as s:
        job = queue.enqueue(s, "noop", movie_id=1, resource_class=ResourceClass.LIGHT)
        job_id = job.id

    with Session(engine) as dispatch_session:
        # Dispatcher's SELECT — this is what seeds the identity map with queued.
        seen = dispatch_session.exec(select(Job).where(Job.state == JobState.QUEUED)).all()
        assert [j.id for j in seen] == [job_id]

        # Concurrent cancel commits on a different connection, after the SELECT.
        with Session(engine) as cancel_session:
            assert queue.cancel_job(cancel_session, job_id) is True

        # The claim must fail: the row is no longer queued.
        assert sched._mark_processing(dispatch_session, job_id) is False

    assert state_of(engine, job_id) == JobState.CANCELLED


def test_mark_processing_claims_queued_job(engine):
    """Positive control: a genuinely queued row is claimed exactly once."""
    sched = JobScheduler(engine, {}, registry=ProcessRegistry())
    with Session(engine) as s:
        job = queue.enqueue(s, "noop", movie_id=1, resource_class=ResourceClass.LIGHT)
        job_id = job.id

    with Session(engine) as s:
        assert sched._mark_processing(s, job_id) is True
    assert state_of(engine, job_id) == JobState.PROCESSING

    # A second claim of the same row is rejected (already processing).
    with Session(engine) as s:
        assert sched._mark_processing(s, job_id) is False


def test_finalize_does_not_overwrite_cancelled(engine):
    """A finalize landing after a cancel must not resurrect the row."""
    sched = JobScheduler(engine, {}, registry=ProcessRegistry())
    with Session(engine) as s:
        job = queue.enqueue(s, "noop", movie_id=1, resource_class=ResourceClass.LIGHT)
        job.state = JobState.PROCESSING
        s.add(job)
        s.commit()
        cancelled_id = job.id
    with Session(engine) as s:
        assert queue.cancel_job(s, cancelled_id) is True

    # Guarded WHERE state='processing' → no-op over a cancelled row.
    sched._finalize_success(cancelled_id)
    assert state_of(engine, cancelled_id) == JobState.CANCELLED

    # Positive control: a still-processing row IS finalized to done.
    with Session(engine) as s:
        job2 = queue.enqueue(s, "noop", movie_id=2, resource_class=ResourceClass.LIGHT)
        job2.state = JobState.PROCESSING
        s.add(job2)
        s.commit()
        processing_id = job2.id
    sched._finalize_success(processing_id)
    assert state_of(engine, processing_id) == JobState.DONE


# ---------------------------------------------------------------------------
# Requeue into a different pool (F1): x264 fallback leaves the GPU pool
# ---------------------------------------------------------------------------

def test_requeue_returns_processing_job_to_queue_in_new_pool(engine):
    """_requeue flips processing→queued, switches pool, merges payload (F1)."""
    sched = JobScheduler(engine, {}, registry=ProcessRegistry())
    with Session(engine) as s:
        job = queue.enqueue(
            s, JobType.OPTIMIZE, movie_id=1, resource_class=ResourceClass.GPU,
            payload={"action": "transcode"},
        )
        job.state = JobState.PROCESSING
        job.started_at = datetime.now(timezone.utc)
        s.add(job)
        s.commit()
        job_id = job.id

    sched._requeue(job_id, ResourceClass.CPU_HEAVY, {"force_x264": True, "fallback_reason": "boom"})

    with Session(engine) as s:
        job = s.get(Job, job_id)
        assert job.state == JobState.QUEUED
        assert job.resource_class == ResourceClass.CPU_HEAVY
        assert job.started_at is None
        # payload merged, not replaced — the original keys survive.
        assert job.payload["force_x264"] is True
        assert job.payload["fallback_reason"] == "boom"
        assert job.payload["action"] == "transcode"


def test_requeue_does_not_revive_a_cancelled_job(engine):
    """Cancel race: a cancel that lands before requeue must win (guarded UPDATE)."""
    sched = JobScheduler(engine, {}, registry=ProcessRegistry())
    with Session(engine) as s:
        job = queue.enqueue(s, JobType.OPTIMIZE, movie_id=1, resource_class=ResourceClass.GPU)
        job.state = JobState.PROCESSING
        s.add(job)
        s.commit()
        job_id = job.id
    with Session(engine) as s:
        assert queue.cancel_job(s, job_id) is True  # cancel wins the row first

    sched._requeue(job_id, ResourceClass.CPU_HEAVY, {"force_x264": True})

    # Guarded WHERE state='processing' → the cancelled row is left untouched.
    assert state_of(engine, job_id) == JobState.CANCELLED


def test_requeue_flow_end_to_end_reaches_done_without_looping(engine):
    """A handler that requeues once (NVENC exhausted) then succeeds on the forced
    x264 run: the job ends DONE in CPU_HEAVY with force_x264, running exactly twice."""
    runs = []

    def handler(ctx):
        runs.append(dict(ctx.payload))
        if not ctx.payload.get("force_x264"):
            raise JobRequeue(ResourceClass.CPU_HEAVY, {"force_x264": True, "fallback_reason": "nvenc"})
        # forced x264 run — succeed (loop prevention: never requeues again)

    sched = JobScheduler(
        engine, {JobType.OPTIMIZE: handler}, registry=ProcessRegistry(),
        gpu_capacity=1, cpu_heavy_capacity=1,
    )
    with Session(engine) as s:
        job = queue.enqueue(s, JobType.OPTIMIZE, movie_id=1, resource_class=ResourceClass.GPU)
        job_id = job.id
    try:
        sched.start()
        assert wait_until(lambda: state_of(engine, job_id) == JobState.DONE)
    finally:
        sched.stop()

    assert len(runs) == 2  # first (GPU) requeued, second (CPU_HEAVY, force_x264) ran
    assert runs[0].get("force_x264") is not True
    assert runs[1].get("force_x264") is True
    with Session(engine) as s:
        assert s.get(Job, job_id).resource_class == ResourceClass.CPU_HEAVY


def test_dispatch_loop_survives_iteration_exception(engine, monkeypatch):
    """A raised exception in one dispatch iteration must not kill the dispatcher."""
    ran = []
    sched = JobScheduler(
        engine,
        {"noop": lambda ctx: ran.append(ctx.job_id)},
        registry=ProcessRegistry(),
        light_capacity=1,
        poll_interval=0.01,
    )
    real_dispatch = sched._try_dispatch_one
    calls = {"n": 0}

    def flaky_dispatch():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom in dispatch iteration")
        return real_dispatch()

    monkeypatch.setattr(sched, "_try_dispatch_one", flaky_dispatch)

    with Session(engine) as s:
        job = queue.enqueue(s, "noop", movie_id=1, resource_class=ResourceClass.LIGHT)
        job_id = job.id
    try:
        sched.start()
        # The first iteration raised; the loop must have backed off and continued
        # to eventually dispatch and complete the job.
        assert wait_until(lambda: state_of(engine, job_id) == JobState.DONE)
    finally:
        sched.stop()
    assert ran == [job_id]
    assert calls["n"] >= 2  # proves the loop survived past the raising iteration
