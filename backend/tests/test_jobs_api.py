"""
API tests for the jobs router (T1.6) and the D11 legacy-status compatibility
layer, plus the enqueue semantics of the converted trigger endpoints (T1.8).

The scheduler is dormant under tests (``MG_ENABLE_SCHEDULER=0``), so jobs stay
``queued`` unless a test moves them through states directly — which is exactly
what the compatibility-shape tests need.
"""

from sqlmodel import col, select

from backend.jobs.models import Job, JobState, JobType, Priority
from backend.models import Movie


def _add_movie(session, i: int = 1, path: str = None) -> Movie:
    movie = Movie(
        designation=f"TEST-{i:03d}",
        filename=f"test-{i}.mp4",
        path=path or f"C:/nonexistent/test-{i}.mp4",
    )
    session.add(movie)
    session.commit()
    session.refresh(movie)
    return movie


def _get_job(session, job_id: int) -> Job:
    session.expire_all()
    return session.get(Job, job_id)


def _all_jobs(session):
    session.expire_all()
    return list(session.exec(select(Job).order_by(col(Job.id))).all())


# ---------------------------------------------------------------------------
# Trigger endpoints — enqueue semantics (URLs unchanged)
# ---------------------------------------------------------------------------

def test_optimize_endpoint_enqueues_interactive_job(client, db_session):
    movie = _add_movie(db_session)
    resp = client.post(f"/movies/{movie.id}/optimize")
    assert resp.status_code == 200
    data = resp.json()
    assert data["message"]
    job = _get_job(db_session, data["job_id"])
    assert job.type == JobType.OPTIMIZE
    assert job.movie_id == movie.id
    assert job.priority == Priority.INTERACTIVE
    assert job.state == JobState.QUEUED


def test_optimize_endpoint_dedupes_repeat_trigger(client, db_session):
    movie = _add_movie(db_session)
    first = client.post(f"/movies/{movie.id}/optimize").json()["job_id"]
    second = client.post(f"/movies/{movie.id}/optimize").json()["job_id"]
    assert first == second
    assert len(_all_jobs(db_session)) == 1


def test_optimize_batch_expands_to_n_jobs(client, db_session):
    ids = [_add_movie(db_session, i).id for i in range(1, 4)]
    data = client.post("/movies/optimize/batch").json()
    assert data["count"] == 3
    assert data["batch_id"]
    jobs = _all_jobs(db_session)
    assert {j.movie_id for j in jobs} == set(ids)
    assert all(j.batch_id == data["batch_id"] for j in jobs)
    assert all(j.priority == Priority.BATCH for j in jobs)


def test_faststart_endpoint_carries_overwrite_payload(client, db_session):
    movie = _add_movie(db_session)
    resp = client.post(f"/movies/{movie.id}/faststart?overwrite=false")
    job = _get_job(db_session, resp.json()["job_id"])
    assert job.type == JobType.FASTSTART
    assert job.priority == Priority.INTERACTIVE
    assert job.payload == {"overwrite": False}


def test_generate_thumbnail_single_enqueues_job(client, db_session):
    movie = _add_movie(db_session)
    data = client.post(f"/movies/{movie.id}/generate-thumbnail?force=true").json()
    assert data["message"] == "Started thumbnail generation"
    job = _get_job(db_session, data["job_id"])
    assert job.type == JobType.THUMBNAIL
    assert job.priority == Priority.INTERACTIVE
    assert job.payload == {"force": True}


def test_generate_thumbnails_batch_enqueues_only_missing(client, db_session, tmp_path):
    video_a = tmp_path / "a.mp4"
    video_a.write_bytes(b"x")
    video_b = tmp_path / "b.mp4"
    video_b.write_bytes(b"x")
    (tmp_path / "b.jpg").write_bytes(b"thumb")  # b already has a thumbnail

    m1 = _add_movie(db_session, 1, path=str(video_a))
    _add_movie(db_session, 2, path=str(video_b))

    data = client.post("/movies/generate-thumbnails").json()
    assert data["message"] == "Started generation task"
    assert data["count"] == 1
    jobs = _all_jobs(db_session)
    assert [j.movie_id for j in jobs] == [m1.id]
    assert jobs[0].batch_id == data["batch_id"]


def test_import_enqueues_thumbnail_and_probe_jobs(client, db_session, tmp_path):
    # WP2: import now runs the playability pipeline — it enqueues a PROBE job
    # (the probe handler later enqueues OPTIMIZE per the D7 policy) plus the
    # thumbnail job. ``faststart=true`` is accepted as a backward-compatible
    # alias for ``auto_process``.
    (tmp_path / "IMPORT-001.mp4").write_bytes(b"x")
    resp = client.post(
        "/movies/import?generate_thumbnails=true&faststart=true",
        json={"path": str(tmp_path)},
    )
    assert resp.status_code == 200
    assert resp.json()["added"] == 1
    jobs = _all_jobs(db_session)
    assert sorted(j.type for j in jobs) == [JobType.PROBE, JobType.THUMBNAIL]
    assert all(j.priority == Priority.IMPORT for j in jobs)
    assert all(j.batch_id for j in jobs)


def test_import_without_thumbnails_propagates_pipeline_preference(client, db_session, tmp_path):
    (tmp_path / "IMPORT-002.mp4").write_bytes(b"x")

    resp = client.post(
        "/movies/import?generate_thumbnails=false&auto_process=true",
        json={"path": str(tmp_path)},
    )

    assert resp.status_code == 200
    jobs = _all_jobs(db_session)
    assert [job.type for job in jobs] == [JobType.PROBE]
    assert jobs[0].payload == {"generate_thumbnail": False}


# ---------------------------------------------------------------------------
# Jobs router (T1.6)
# ---------------------------------------------------------------------------

JOB_DICT_KEYS = {
    "id", "type", "movie_id", "batch_id", "priority", "resource_class",
    "state", "progress", "detail", "error", "created_at", "started_at", "finished_at",
}


def test_jobs_active_ordering_and_shape(client, db_session):
    _add_movie(db_session, 1)
    m2 = _add_movie(db_session, 2)
    client.post("/movies/optimize/batch")  # BATCH priority
    client.post(f"/movies/{m2.id}/generate-thumbnail")  # INTERACTIVE priority

    jobs = client.get("/jobs/active").json()
    assert len(jobs) == 3
    assert jobs[0]["type"] == JobType.THUMBNAIL  # interactive dispatches first
    assert all(set(j.keys()) == JOB_DICT_KEYS for j in jobs)
    assert all(j["state"] == JobState.QUEUED for j in jobs)


def test_movie_jobs_lists_newest_first(client, db_session):
    movie = _add_movie(db_session)
    first = client.post(f"/movies/{movie.id}/optimize").json()["job_id"]
    second = client.post(f"/movies/{movie.id}/faststart").json()["job_id"]
    ids = [j["id"] for j in client.get(f"/movies/{movie.id}/jobs").json()]
    assert ids == [second, first]


def test_post_jobs_generic_enqueue(client, db_session):
    movie = _add_movie(db_session)
    data = client.post(
        "/jobs",
        json={"type": "thumbnail", "movie_id": movie.id, "priority": 0, "payload": {"force": True}},
    ).json()
    assert data["ok"] is True
    assert data["job"]["type"] == JobType.THUMBNAIL
    job = _get_job(db_session, data["job_id"])
    assert job.priority == 0
    assert job.payload == {"force": True}

    batch = client.post("/jobs", json={"type": "optimize", "movie_ids": [movie.id]}).json()
    assert batch["count"] == 1
    assert batch["batch_id"]

    assert client.post("/jobs", json={"type": "bogus"}).status_code == 400
    assert (
        client.post("/jobs", json={"type": "optimize", "movie_id": 1, "movie_ids": [2]}).status_code
        == 400
    )


def test_cancel_job_endpoint(client, db_session):
    movie = _add_movie(db_session)
    job_id = client.post(f"/movies/{movie.id}/optimize").json()["job_id"]

    data = client.post(f"/jobs/{job_id}/cancel").json()
    assert data["ok"] is True
    assert data["job"]["state"] == JobState.CANCELLED
    assert client.get("/jobs/active").json() == []

    # Cancelling a terminal job is a no-op; unknown job is 404.
    assert client.post(f"/jobs/{job_id}/cancel").json()["ok"] is False
    assert client.post("/jobs/99999/cancel").status_code == 404


def test_cancel_batch_endpoint(client, db_session):
    for i in range(1, 4):
        _add_movie(db_session, i)
    batch_id = client.post("/movies/optimize/batch").json()["batch_id"]

    data = client.post(f"/jobs/cancel-batch/{batch_id}").json()
    assert data["ok"] is True
    assert data["cancelled"] == 3
    assert data["summary"]["counts"][JobState.CANCELLED] == 3
    assert client.get("/jobs/active").json() == []


# ---------------------------------------------------------------------------
# D11 compatibility layer — legacy shapes backfilled from the job table
# ---------------------------------------------------------------------------

LEGACY_OPTIMIZE_ITEM_KEYS = {"is_running", "ok", "details", "action", "output_path", "overwritten"}


def test_optimize_status_idle_matches_legacy_shape(client, db_session):
    movie = _add_movie(db_session)
    assert client.get(f"/movies/{movie.id}/optimize-status").json() == {
        "is_running": False, "ok": False, "details": "Idle", "action": None,
    }


def test_optimize_status_follows_job_lifecycle(client, db_session):
    movie = _add_movie(db_session)
    job_id = client.post(f"/movies/{movie.id}/optimize").json()["job_id"]

    status = client.get(f"/movies/{movie.id}/optimize-status").json()
    assert set(status) == LEGACY_OPTIMIZE_ITEM_KEYS
    assert status["is_running"] is True
    assert status["ok"] is False

    job = _get_job(db_session, job_id)
    job.state = JobState.PROCESSING
    job.detail = "Transcoding (optimize)..."
    job.payload = {"action": "transcode"}
    db_session.add(job)
    db_session.commit()
    status = client.get(f"/movies/{movie.id}/optimize-status").json()
    assert status["is_running"] is True
    assert status["details"] == "Transcoding (optimize)..."
    assert status["action"] == "transcode"

    job = _get_job(db_session, job_id)
    job.state = JobState.DONE
    job.detail = "Optimized and replaced original"
    job.payload = {"action": "transcode", "output_path": "", "overwritten": True}
    db_session.add(job)
    db_session.commit()
    assert client.get(f"/movies/{movie.id}/optimize-status").json() == {
        "is_running": False, "ok": True, "details": "Optimized and replaced original",
        "action": "transcode", "output_path": "", "overwritten": True,
    }


def test_optimize_status_failed_maps_error(client, db_session):
    movie = _add_movie(db_session)
    job_id = client.post(f"/movies/{movie.id}/optimize").json()["job_id"]
    job = _get_job(db_session, job_id)
    job.state = JobState.FAILED
    job.error = "Transcode failed: boom"
    db_session.add(job)
    db_session.commit()

    status = client.get(f"/movies/{movie.id}/optimize-status").json()
    assert status["is_running"] is False
    assert status["ok"] is False
    assert status["details"] == "Transcode failed: boom"


def test_faststart_status_shapes(client, db_session):
    movie = _add_movie(db_session)
    assert client.get(f"/movies/{movie.id}/faststart-status").json() == {
        "is_running": False, "ok": False, "details": "Idle", "output_path": "",
    }

    job_id = client.post(f"/movies/{movie.id}/faststart").json()["job_id"]
    status = client.get(f"/movies/{movie.id}/faststart-status").json()
    assert set(status) == {"is_running", "ok", "details", "output_path", "overwrite"}
    assert status["is_running"] is True
    assert status["overwrite"] is True

    job = _get_job(db_session, job_id)
    job.state = JobState.DONE
    job.detail = "Completed"
    job.payload = {"overwrite": True, "output_path": movie.path}
    db_session.add(job)
    db_session.commit()
    status = client.get(f"/movies/{movie.id}/faststart-status").json()
    assert status["ok"] is True
    assert status["output_path"] == movie.path


def test_thumbnail_status_shapes(client, db_session):
    movie = _add_movie(db_session)
    assert client.get(f"/movies/{movie.id}/thumbnail-generation-status").json() == {
        "is_running": False, "ok": False, "details": "Idle",
    }
    client.post(f"/movies/{movie.id}/generate-thumbnail")
    status = client.get(f"/movies/{movie.id}/thumbnail-generation-status").json()
    assert set(status) == {"is_running", "ok", "details"}
    assert status["is_running"] is True


def test_optimize_batch_status_idle_matches_legacy_shape(client):
    assert client.get("/movies/optimize/batch-status").json() == {
        "is_running": False, "total": 0, "current": 0, "details": "Idle",
        "stop_requested": False, "processed": 0, "skipped": 0, "failed": 0,
        "action": None, "tasks": {}, "last_error": "",
    }


def test_optimize_batch_status_progress_counters(client, db_session):
    movies = [_add_movie(db_session, i) for i in range(1, 5)]
    client.post("/movies/optimize/batch")

    jobs = _all_jobs(db_session)
    jobs[0].state = JobState.DONE
    jobs[0].detail = "Optimized and replaced original"
    jobs[1].state = JobState.DONE
    jobs[1].detail = "No optimization needed"  # legacy counted as skipped
    jobs[2].state = JobState.FAILED
    jobs[2].error = "boom"
    jobs[3].state = JobState.PROCESSING
    jobs[3].detail = "Transcoding (optimize)..."
    for job in jobs:
        db_session.add(job)
    db_session.commit()

    status = client.get("/movies/optimize/batch-status").json()
    assert status["is_running"] is True
    assert status["total"] == 4
    assert status["current"] == 3  # terminal jobs, matches the old completed counter
    assert status["processed"] == 1
    assert status["skipped"] == 1
    assert status["failed"] == 1
    assert status["last_error"] == "boom"
    label = movies[3].filename
    assert status["tasks"] == {label: f"{label}: Transcoding (optimize)..."}
    assert status["details"] == f"{label}: Transcoding (optimize)..."

    jobs = _all_jobs(db_session)
    jobs[3].state = JobState.DONE
    jobs[3].detail = "Optimized and replaced original"
    db_session.add(jobs[3])
    db_session.commit()
    status = client.get("/movies/optimize/batch-status").json()
    assert status["is_running"] is False
    assert status["current"] == 4
    assert status["details"] == "Completed (processed 2, skipped 1, failed 1)"


def test_optimize_batch_stop_cancels_batch_jobs(client, db_session):
    for i in range(1, 3):
        _add_movie(db_session, i)
    client.post("/movies/optimize/batch")

    assert client.post("/movies/optimize/batch-stop").json() == {"ok": True}
    assert client.get("/jobs/active").json() == []
    status = client.get("/movies/optimize/batch-status").json()
    assert status["is_running"] is False
    assert status["details"] == "Stopped by user"


def test_batch_stop_leaves_interactive_jobs_alone(client, db_session):
    m1 = _add_movie(db_session, 1)
    _add_movie(db_session, 2)
    single_id = client.post(f"/movies/{m1.id}/optimize").json()["job_id"]
    client.post("/movies/optimize/batch")  # m1 dedupes to the interactive job

    client.post("/movies/optimize/batch-stop")
    active = client.get("/jobs/active").json()
    assert [j["id"] for j in active] == [single_id]


def test_faststart_batch_status_matches_legacy_shape(client, db_session):
    assert client.get("/movies/faststart/batch-status").json() == {
        "is_running": False, "total": 0, "current": 0, "details": "Idle",
        "stop_requested": False, "processed": 0, "skipped": 0, "last_error": "",
    }

    for i in range(1, 3):
        _add_movie(db_session, i)
    client.post("/movies/faststart/batch")
    status = client.get("/movies/faststart/batch-status").json()
    assert set(status) == {
        "is_running", "total", "current", "details",
        "stop_requested", "processed", "skipped", "last_error",
    }
    assert status["is_running"] is True
    assert status["total"] == 2


def test_generation_status_shape_and_stop(client, db_session, tmp_path):
    assert client.get("/movies/generation-status").json() == {
        "is_running": False, "total": 0, "current": 0,
        "details": "Idle", "stop_requested": False,
    }

    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")
    _add_movie(db_session, 1, path=str(video))
    client.post("/movies/generate-thumbnails")

    status = client.get("/movies/generation-status").json()
    assert set(status) == {"is_running", "total", "current", "details", "stop_requested"}
    assert status["is_running"] is True
    assert status["total"] == 1

    assert client.post("/movies/generate-thumbnails/stop").json() == {"ok": True}
    status = client.get("/movies/generation-status").json()
    assert status["is_running"] is False
    assert status["details"] == "Stopped by user"
