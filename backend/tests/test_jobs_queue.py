"""Tests for the persistent job queue: dedupe, batch expansion, cancel, queries."""

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from sqlmodel import select

import backend.jobs.models  # noqa: F401 — register the Job table
from backend.jobs import queue
from backend.jobs.models import (
    Job,
    JobState,
    JobType,
    Priority,
    ResourceClass,
    default_resource_class,
)
from backend.media.runner import ProcessHandle, ProcessRegistry
from backend.models import Movie


def _add_movie(session, movie_id, *, processing_state="queued", web_ready=None):
    movie = Movie(
        id=movie_id, designation=f"X-{movie_id}", filename=f"{movie_id}.mp4",
        path=f"/tmp/{movie_id}.mp4", processing_state=processing_state, web_ready=web_ready,
    )
    session.add(movie)
    session.commit()
    return movie


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


@pytest.fixture()
def session(engine):
    with Session(engine) as s:
        yield s


class _FakePopen:
    def __init__(self):
        self.terminated = False
        self._alive = True

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self.terminated = True
        self._alive = False


# ---------------------------------------------------------------------------
# Enqueue + dedupe (D4)
# ---------------------------------------------------------------------------

def test_enqueue_sets_defaults(session):
    job = queue.enqueue(session, JobType.OPTIMIZE, movie_id=1, priority=Priority.INTERACTIVE)
    assert job.id is not None
    assert job.state == JobState.QUEUED
    assert job.priority == Priority.INTERACTIVE
    assert job.resource_class == default_resource_class(JobType.OPTIMIZE) == ResourceClass.GPU


def test_enqueue_dedupes_same_type_and_movie(session):
    first = queue.enqueue(session, JobType.OPTIMIZE, movie_id=7)
    second = queue.enqueue(session, JobType.OPTIMIZE, movie_id=7)
    assert first.id == second.id
    rows = list(session.exec(select(Job).where(Job.movie_id == 7)))
    assert len(rows) == 1


def test_enqueue_dedupe_ignores_terminal_jobs(session):
    first = queue.enqueue(session, JobType.OPTIMIZE, movie_id=3)
    first.state = JobState.DONE
    session.add(first)
    session.commit()
    second = queue.enqueue(session, JobType.OPTIMIZE, movie_id=3)
    assert second.id != first.id


def test_enqueue_dedupe_scoped_by_type(session):
    a = queue.enqueue(session, JobType.OPTIMIZE, movie_id=5)
    b = queue.enqueue(session, JobType.THUMBNAIL, movie_id=5)
    assert a.id != b.id


def test_enqueue_without_movie_id_never_dedupes(session):
    a = queue.enqueue(session, JobType.OPTIMIZE)
    b = queue.enqueue(session, JobType.OPTIMIZE)
    assert a.id != b.id


# ---------------------------------------------------------------------------
# Batch expansion
# ---------------------------------------------------------------------------

def test_enqueue_batch_expands_into_single_jobs(session):
    jobs = queue.enqueue_batch(session, JobType.OPTIMIZE, [1, 2, 3], priority=Priority.BATCH)
    assert len(jobs) == 3
    batch_ids = {j.batch_id for j in jobs}
    assert len(batch_ids) == 1 and None not in batch_ids
    assert all(j.priority == Priority.BATCH for j in jobs)


def test_enqueue_batch_respects_dedupe(session):
    queue.enqueue(session, JobType.OPTIMIZE, movie_id=2, priority=Priority.INTERACTIVE)
    jobs = queue.enqueue_batch(session, JobType.OPTIMIZE, [1, 2, 3])
    # movie 2 already had an active job → returned existing, keeps its priority.
    movie2 = [j for j in jobs if j.movie_id == 2][0]
    assert movie2.priority == Priority.INTERACTIVE


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------

def test_cancel_queued_job_goes_straight_to_cancelled(session):
    job = queue.enqueue(session, JobType.OPTIMIZE, movie_id=1)
    assert queue.cancel_job(session, job.id) is True
    session.refresh(job)
    assert job.state == JobState.CANCELLED
    assert job.finished_at is not None


def test_cancel_processing_job_terminates_process(session):
    reg = ProcessRegistry()
    job = queue.enqueue(session, JobType.OPTIMIZE, movie_id=1)
    job.state = JobState.PROCESSING
    session.add(job)
    session.commit()

    fake = _FakePopen()
    reg.register(ProcessHandle(id=str(job.id), process=fake, cmd=["ffmpeg"]))

    assert queue.cancel_job(session, job.id, registry=reg) is True
    session.refresh(job)
    assert job.state == JobState.CANCELLED
    assert fake.terminated is True


def test_cancel_terminal_job_is_noop(session):
    job = queue.enqueue(session, JobType.OPTIMIZE, movie_id=1)
    job.state = JobState.DONE
    session.add(job)
    session.commit()
    assert queue.cancel_job(session, job.id) is False


def test_cancel_batch_cancels_all_active(session):
    jobs = queue.enqueue_batch(session, JobType.OPTIMIZE, [1, 2, 3])
    batch_id = jobs[0].batch_id
    # One is already done — should be left alone.
    jobs[0].state = JobState.DONE
    session.add(jobs[0])
    session.commit()

    count = queue.cancel_batch(session, batch_id)
    assert count == 2
    states = {j.movie_id: session.get(Job, j.id).state for j in jobs}
    assert states[1] == JobState.DONE
    assert states[2] == JobState.CANCELLED
    assert states[3] == JobState.CANCELLED


def test_cancel_all_cancels_every_active_job(session):
    queue.enqueue(session, JobType.OPTIMIZE, movie_id=1)
    queue.enqueue(session, JobType.THUMBNAIL, movie_id=2)
    assert queue.cancel_all(session) == 2
    assert queue.get_active_jobs(session) == []


# ---------------------------------------------------------------------------
# F1: cancellation converges the owning movie's pipeline state
# ---------------------------------------------------------------------------

def test_cancel_optimize_job_resets_movie_to_none(session):
    movie = _add_movie(session, 1, processing_state="processing", web_ready=False)
    job = queue.enqueue(session, JobType.OPTIMIZE, movie_id=movie.id)
    job.state = JobState.PROCESSING
    session.add(job)
    session.commit()

    assert queue.cancel_job(session, job.id) is True
    session.refresh(movie)
    assert movie.processing_state == "none"
    assert movie.web_ready is False  # web_ready is deliberately left untouched


def test_cancel_queued_probe_job_resets_movie_to_none(session):
    movie = _add_movie(session, 2, processing_state="queued", web_ready=True)
    job = queue.enqueue(session, JobType.PROBE, movie_id=movie.id)

    assert queue.cancel_job(session, job.id) is True
    session.refresh(movie)
    assert movie.processing_state == "none"
    assert movie.web_ready is True  # a playable file stays playable


def test_cancel_batch_reconciles_every_movie(session):
    movies = [_add_movie(session, mid, processing_state="queued") for mid in (10, 11, 12)]
    jobs = queue.enqueue_batch(session, JobType.OPTIMIZE, [m.id for m in movies])
    batch_id = jobs[0].batch_id

    assert queue.cancel_batch(session, batch_id) == 3
    for movie in movies:
        session.refresh(movie)
        assert movie.processing_state == "none"


def test_cancel_thumbnail_job_does_not_touch_movie_state(session):
    movie = _add_movie(session, 3, processing_state="queued")
    job = queue.enqueue(session, JobType.THUMBNAIL, movie_id=movie.id)

    assert queue.cancel_job(session, job.id) is True
    session.refresh(movie)
    # Thumbnails are cosmetic — cancelling one must not reset the pipeline state.
    assert movie.processing_state == "queued"


def test_cancel_does_not_reset_a_ready_movie(session):
    # A movie already 'ready' (e.g. an interactive re-optimize was cancelled)
    # must not be dragged back to 'none'.
    movie = _add_movie(session, 4, processing_state="ready", web_ready=True)
    job = queue.enqueue(session, JobType.OPTIMIZE, movie_id=movie.id)

    assert queue.cancel_job(session, job.id) is True
    session.refresh(movie)
    assert movie.processing_state == "ready"


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def test_get_active_jobs_orders_by_priority_then_id(session):
    low = queue.enqueue(session, JobType.OPTIMIZE, movie_id=1, priority=Priority.BATCH)
    high = queue.enqueue(session, JobType.OPTIMIZE, movie_id=2, priority=Priority.INTERACTIVE)
    mid = queue.enqueue(session, JobType.OPTIMIZE, movie_id=3, priority=Priority.IMPORT)
    active = queue.get_active_jobs(session)
    assert [j.id for j in active] == [high.id, mid.id, low.id]


def test_get_jobs_for_movie_newest_first(session):
    a = queue.enqueue(session, JobType.THUMBNAIL, movie_id=9)
    b = queue.enqueue(session, JobType.OPTIMIZE, movie_id=9)
    jobs = queue.get_jobs_for_movie(session, 9)
    assert [j.id for j in jobs] == [b.id, a.id]


def test_get_batch_summary_counts_states(session):
    jobs = queue.enqueue_batch(session, JobType.OPTIMIZE, [1, 2, 3])
    batch_id = jobs[0].batch_id
    jobs[0].state = JobState.DONE
    jobs[1].state = JobState.FAILED
    session.add(jobs[0])
    session.add(jobs[1])
    session.commit()

    summary = queue.get_batch_summary(session, batch_id)
    assert summary["total"] == 3
    assert summary["counts"][JobState.DONE] == 1
    assert summary["counts"][JobState.FAILED] == 1
    assert summary["counts"][JobState.QUEUED] == 1
