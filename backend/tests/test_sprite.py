"""
WP3 T3.3 sprite-preview tests (design D10).

Covers: sprite grid geometry (long / short / sub-second clips), sheet + JSON
generation against a mocked ffmpeg runner, the sprite job handler (idempotent
skip / force / failure-is-not-movie-failure), the sprite + sprite-meta
endpoints, the throttled + disk-cached ``/preview`` fallback, the pipeline
enqueue conditions (probe says "none" → sprite; optimize success → sprite;
cancel / failure → none), and one lavfi integration run of the real pipeline.
"""

import json
import os
import subprocess
import time

import pytest
from PIL import Image
from sqlmodel import select

from backend.jobs import queue
from backend.jobs.context import JobContext, JobExecutionError
from backend.jobs.models import Job, JobType, Priority, ResourceClass, default_resource_class
from backend.media.ffmpeg import resolve_binary
from backend.models import Movie
from backend.services import pipeline, preview_cache, sprite_service


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def add_movie(session, path, **kw):
    movie = Movie(designation="S-001", filename=os.path.basename(str(path)), path=str(path), **kw)
    session.add(movie)
    session.commit()
    session.refresh(movie)
    return movie


def jobs_for(session, movie_id):
    return list(session.exec(select(Job).where(Job.movie_id == movie_id)).all())


def make_video(tmp_path, name="clip.mp4", age_seconds=100.0):
    """A stand-in video file whose mtime sits ``age_seconds`` in the past."""
    video = tmp_path / name
    video.write_bytes(b"x")
    old = time.time() - age_seconds
    os.utime(video, (old, old))
    return video


def write_sprite_files(video_path, meta=None):
    """Write a plausible sprite jpg + json next to ``video_path`` (fresh now)."""
    jpg, js = sprite_service.sprite_paths(str(video_path))
    Image.new("RGB", (1600, 900), (5, 5, 5)).save(jpg, "JPEG")
    payload = meta or {
        "version": 1, "cols": 10, "rows": 10, "count": 100,
        "interval": 1.2, "tile_width": 160, "tile_height": 90, "duration": 120.0,
    }
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    return jpg, js


def _fake_sheet_runner(monkeypatch, sheet_size=(1600, 900), rc=0):
    """Replace the ffmpeg execution helper: 'render' a solid sheet with PIL."""
    calls = []

    def fake_run(build_cmd):
        cmd = build_cmd(False)
        calls.append(cmd)
        if rc == 0:
            Image.new("RGB", sheet_size, (10, 20, 30)).save(cmd[-1], "JPEG")
        return subprocess.CompletedProcess(cmd, rc, b"", b"boom" if rc else b"")

    monkeypatch.setattr(sprite_service.media_frames, "run_with_software_fallback", fake_run)
    return calls


def sprite_ctx(db_engine, job, movie):
    return JobContext(
        engine=db_engine, job_id=job.id, job_type=JobType.SPRITE,
        movie_id=movie.id, payload=job.payload or {},
    )


# ===========================================================================
# Geometry: sprite_layout
# ===========================================================================

def test_layout_long_clip_full_grid():
    layout = sprite_service.sprite_layout(3600.0)
    assert (layout.count, layout.cols, layout.rows) == (100, 10, 10)
    assert layout.interval == pytest.approx(36.0)


def test_layout_exactly_100s():
    layout = sprite_service.sprite_layout(100.0)
    assert (layout.count, layout.cols, layout.rows) == (100, 10, 10)
    assert layout.interval == pytest.approx(1.0)


def test_layout_short_clip_uses_actual_frame_count():
    layout = sprite_service.sprite_layout(30.7)
    assert (layout.count, layout.cols, layout.rows) == (30, 10, 3)
    assert layout.interval == pytest.approx(30.7 / 30)
    assert layout.interval >= sprite_service.SPRITE_MIN_INTERVAL


def test_layout_tiny_clip_single_row():
    layout = sprite_service.sprite_layout(5.5)
    assert (layout.count, layout.cols, layout.rows) == (5, 5, 1)
    assert layout.interval == pytest.approx(1.1)


def test_layout_subsecond_clip_one_tile():
    layout = sprite_service.sprite_layout(0.5)
    assert (layout.count, layout.cols, layout.rows) == (1, 1, 1)


def test_layout_rejects_nonpositive_duration():
    with pytest.raises(ValueError):
        sprite_service.sprite_layout(0.0)


# ===========================================================================
# Paths / freshness / meta loading
# ===========================================================================

def test_sprite_paths_shape(tmp_path):
    jpg, js = sprite_service.sprite_paths(str(tmp_path / "m.mp4"))
    assert jpg.endswith("m.sprite.jpg") and js.endswith("m.sprite.json")


def test_is_sprite_fresh_missing_files(tmp_path):
    video = make_video(tmp_path)
    assert sprite_service.is_sprite_fresh(str(video)) is False


def test_is_sprite_fresh_true_when_newer(tmp_path):
    video = make_video(tmp_path)
    write_sprite_files(video)
    assert sprite_service.is_sprite_fresh(str(video)) is True


def test_is_sprite_fresh_false_when_video_newer(tmp_path):
    video = make_video(tmp_path)
    jpg, js = write_sprite_files(video)
    old = time.time() - 500
    os.utime(jpg, (old, old))
    os.utime(js, (old, old))
    assert sprite_service.is_sprite_fresh(str(video)) is False


def test_load_sprite_meta_paths(tmp_path):
    video = make_video(tmp_path)
    assert sprite_service.load_sprite_meta(str(video)) is None  # missing

    _, js = sprite_service.sprite_paths(str(video))
    with open(js, "w", encoding="utf-8") as fh:
        fh.write("{not json")
    assert sprite_service.load_sprite_meta(str(video)) is None  # corrupt

    with open(js, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "cols": 10}, fh)
    assert sprite_service.load_sprite_meta(str(video)) is None  # incomplete

    write_sprite_files(video)
    meta = sprite_service.load_sprite_meta(str(video))
    assert meta is not None and meta["count"] == 100


# ===========================================================================
# generate_sprite against a mocked runner
# ===========================================================================

def test_generate_sprite_writes_sheet_and_index(tmp_path, monkeypatch):
    video = make_video(tmp_path)
    calls = _fake_sheet_runner(monkeypatch, sheet_size=(1600, 900))

    meta = sprite_service.generate_sprite(str(video), duration=120.0)

    jpg, js = sprite_service.sprite_paths(str(video))
    assert os.path.exists(jpg) and os.path.exists(js)
    # F3: a generated_at cache-bust token (the jpg's int mtime) is included; the
    # rest of the geometry is exactly as before.
    generated_at = meta.pop("generated_at")
    assert isinstance(generated_at, int)
    assert generated_at == int(os.path.getmtime(jpg))
    assert meta == {
        "version": sprite_service.SPRITE_VERSION,
        "cols": 10, "rows": 10, "count": 100,
        "interval": 1.2, "tile_width": 160, "tile_height": 90,
        "duration": 120.0,
    }
    meta["generated_at"] = generated_at  # restore for the round-trip check below
    with open(js, "r", encoding="utf-8") as fh:
        assert json.load(fh) == meta
    assert sprite_service.is_sprite_fresh(str(video)) is True
    # fine interval (1.2s) → full decode, no keyframe-only flag
    assert "-skip_frame" not in calls[0]


def test_generate_sprite_coarse_interval_uses_keyframes_only(tmp_path, monkeypatch):
    video = make_video(tmp_path)
    calls = _fake_sheet_runner(monkeypatch)
    sprite_service.generate_sprite(str(video), duration=3600.0)
    assert "-skip_frame" in calls[0] and "nokey" in calls[0]


def test_generate_sprite_keyframe_starvation_retries_full_decode(tmp_path, monkeypatch):
    video = make_video(tmp_path)
    calls = []

    def fake_run(build_cmd):
        cmd = build_cmd(False)
        calls.append(cmd)
        if len(calls) > 1:  # only the full-decode retry produces the sheet
            Image.new("RGB", (1600, 900), (1, 2, 3)).save(cmd[-1], "JPEG")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(sprite_service.media_frames, "run_with_software_fallback", fake_run)
    meta = sprite_service.generate_sprite(str(video), duration=3600.0)

    assert len(calls) == 2
    assert "-skip_frame" in calls[0] and "-skip_frame" not in calls[1]
    assert meta["count"] == 100


def test_generate_sprite_failure_raises_and_leaves_no_files(tmp_path, monkeypatch):
    video = make_video(tmp_path)
    _fake_sheet_runner(monkeypatch, rc=1)

    with pytest.raises(sprite_service.SpriteError):
        sprite_service.generate_sprite(str(video), duration=120.0)

    jpg, js = sprite_service.sprite_paths(str(video))
    assert not os.path.exists(jpg) and not os.path.exists(js)
    assert not os.path.exists(os.path.splitext(str(video))[0] + ".sprite.tmp.jpg")


# ===========================================================================
# sprite_handler
# ===========================================================================

def test_sprite_default_resource_class_is_light():
    assert default_resource_class(JobType.SPRITE) == ResourceClass.LIGHT


def test_sprite_handler_registered():
    from backend.jobs.handlers import default_handlers, sprite_handler

    assert default_handlers()[JobType.SPRITE] is sprite_handler


def test_sprite_handler_generates_and_reports(db_engine, db_session, tmp_path, monkeypatch):
    from backend.jobs import handlers

    video = make_video(tmp_path)
    movie = add_movie(db_session, video, media_info={"duration": 120.0})
    job = queue.enqueue(db_session, JobType.SPRITE, movie_id=movie.id, payload={"force": False})

    seen = {}

    def fake_generate(path, duration=None):
        seen["path"], seen["duration"] = path, duration
        return {"version": 1, "cols": 10, "rows": 10, "count": 100,
                "interval": 1.2, "tile_width": 160, "tile_height": 90, "duration": 120.0}

    monkeypatch.setattr(sprite_service, "generate_sprite", fake_generate)
    handlers.sprite_handler(sprite_ctx(db_engine, job, movie))

    assert seen == {"path": str(video), "duration": 120.0}
    db_session.refresh(job)
    assert job.progress == 100.0
    assert job.payload["count"] == 100


def test_sprite_handler_skips_when_fresh(db_engine, db_session, tmp_path, monkeypatch):
    from backend.jobs import handlers

    video = make_video(tmp_path)
    write_sprite_files(video)
    movie = add_movie(db_session, video)
    job = queue.enqueue(db_session, JobType.SPRITE, movie_id=movie.id, payload={"force": False})

    def explode(*_a, **_k):
        raise AssertionError("generate_sprite must not run for a fresh sprite")

    monkeypatch.setattr(sprite_service, "generate_sprite", explode)
    handlers.sprite_handler(sprite_ctx(db_engine, job, movie))

    db_session.refresh(job)
    assert job.detail == "Already exists"


def test_sprite_handler_force_regenerates(db_engine, db_session, tmp_path, monkeypatch):
    from backend.jobs import handlers

    video = make_video(tmp_path)
    write_sprite_files(video)  # fresh — but force overrides
    movie = add_movie(db_session, video)
    job = queue.enqueue(db_session, JobType.SPRITE, movie_id=movie.id, payload={"force": True})

    called = {"n": 0}

    def fake_generate(path, duration=None):
        called["n"] += 1
        return {"version": 1, "cols": 1, "rows": 1, "count": 1,
                "interval": 1.0, "tile_width": 160, "tile_height": 90, "duration": 1.0}

    monkeypatch.setattr(sprite_service, "generate_sprite", fake_generate)
    handlers.sprite_handler(sprite_ctx(db_engine, job, movie))
    assert called["n"] == 1


def test_sprite_handler_failure_fails_job_not_movie(db_engine, db_session, tmp_path, monkeypatch):
    from backend.jobs import handlers

    video = make_video(tmp_path)
    movie = add_movie(db_session, video)
    job = queue.enqueue(db_session, JobType.SPRITE, movie_id=movie.id)

    def boom(*_a, **_k):
        raise sprite_service.SpriteError("render exploded")

    monkeypatch.setattr(sprite_service, "generate_sprite", boom)
    with pytest.raises(JobExecutionError):
        handlers.sprite_handler(sprite_ctx(db_engine, job, movie))

    db_session.refresh(movie)
    # Sprites are cosmetic (like thumbnails): the movie must not turn "failed".
    assert movie.processing_state != "failed"


# ===========================================================================
# Endpoints: /sprite and /sprite-meta
# ===========================================================================

def test_sprite_endpoints_404_for_unknown_movie(client):
    assert client.get("/movies/999999/sprite").status_code == 404
    assert client.get("/movies/999999/sprite-meta").status_code == 404


def test_sprite_endpoints_404_before_generation(client, db_session, tmp_path):
    movie = add_movie(db_session, make_video(tmp_path))
    assert client.get(f"/movies/{movie.id}/sprite").status_code == 404
    assert client.get(f"/movies/{movie.id}/sprite-meta").status_code == 404


def test_sprite_endpoints_serve_generated_files(client, db_session, tmp_path):
    video = make_video(tmp_path)
    write_sprite_files(video)
    movie = add_movie(db_session, video)

    res = client.get(f"/movies/{movie.id}/sprite")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert len(res.content) > 0

    res = client.get(f"/movies/{movie.id}/sprite-meta")
    assert res.status_code == 200
    # F3: meta must be served fresh (no-cache) so a regenerated sheet's new
    # generated_at is seen; the jpg is busted via the ?v= version parameter.
    assert res.headers.get("cache-control") == "no-cache"
    body = res.json()
    assert body["cols"] == 10 and body["rows"] == 10 and body["count"] == 100
    assert body["tile_width"] == 160 and body["tile_height"] == 90


def test_sprite_meta_endpoint_includes_generated_at(client, db_session, tmp_path, monkeypatch):
    # F3: an actually-generated sheet's meta carries the generated_at cache-bust
    # token (the jpg's int mtime), surfaced through the /sprite-meta endpoint.
    video = make_video(tmp_path)
    _fake_sheet_runner(monkeypatch, sheet_size=(1600, 900))
    sprite_service.generate_sprite(str(video), duration=120.0)
    movie = add_movie(db_session, video)

    body = client.get(f"/movies/{movie.id}/sprite-meta").json()
    jpg = sprite_service.sprite_jpg_path(str(video))
    assert body["generated_at"] == int(os.path.getmtime(jpg))


# ===========================================================================
# /preview fallback: snap grid, disk cache, semaphore
# ===========================================================================

@pytest.fixture()
def preview_dir(tmp_path, monkeypatch):
    cache = tmp_path / "preview-cache"
    monkeypatch.setenv("MG_PREVIEW_CACHE_DIR", str(cache))
    return cache


def test_snap_time_grid():
    assert preview_cache.snap_time(12.34, 50.0) == pytest.approx(12.0)   # 1s grid
    assert preview_cache.snap_time(23.0, 1000.0) == pytest.approx(20.0)  # 10s grid
    assert preview_cache.snap_time(999.9, 1000.0) == pytest.approx(999.95)  # end clamp
    assert preview_cache.snap_time(0.0, 50.0) == 0.0


def test_preview_semaphore_concurrency_is_two():
    assert preview_cache.PREVIEW_CONCURRENCY == 2
    assert preview_cache.PREVIEW_SEMAPHORE.acquire(blocking=False)
    assert preview_cache.PREVIEW_SEMAPHORE.acquire(blocking=False)
    try:
        assert not preview_cache.PREVIEW_SEMAPHORE.acquire(blocking=False)
    finally:
        preview_cache.PREVIEW_SEMAPHORE.release()
        preview_cache.PREVIEW_SEMAPHORE.release()


def test_preview_served_from_cache_without_spawning(client, db_session, tmp_path, monkeypatch, preview_dir):
    from backend.routers import media as media_router

    movie = add_movie(db_session, make_video(tmp_path))
    monkeypatch.setattr(media_router, "get_video_duration", lambda _p: 100.0)
    preview_cache.put(movie.id, 12.0, 160, b"CACHED-JPEG")

    def no_spawn(*_a, **_k):
        raise AssertionError("cache hit must not spawn ffmpeg")

    monkeypatch.setattr(media_router.subprocess, "run", no_spawn)

    res = client.get(f"/movies/{movie.id}/preview?t=12.3&w=160")
    assert res.status_code == 200
    assert res.headers["x-preview-source"] == "cache"
    assert res.content == b"CACHED-JPEG"


def test_preview_miss_extracts_then_hits_cache(client, db_session, tmp_path, monkeypatch, preview_dir):
    from backend.routers import media as media_router

    movie = add_movie(db_session, make_video(tmp_path))
    monkeypatch.setattr(media_router, "get_video_duration", lambda _p: 100.0)
    monkeypatch.setattr(media_router, "resolve_binary", lambda *_a: "ffmpeg")

    def fake_run(cmd, **_k):
        return subprocess.CompletedProcess(cmd, 0, stdout=b"FRESH-FRAME", stderr=b"")

    monkeypatch.setattr(media_router.subprocess, "run", fake_run)
    res = client.get(f"/movies/{movie.id}/preview?t=33.4&w=160")
    assert res.status_code == 200
    assert res.headers["x-preview-source"] == "ffmpeg"
    assert res.content == b"FRESH-FRAME"

    def no_spawn(*_a, **_k):
        raise AssertionError("second request must be served from cache")

    monkeypatch.setattr(media_router.subprocess, "run", no_spawn)
    res = client.get(f"/movies/{movie.id}/preview?t=33.4&w=160")
    assert res.status_code == 200
    assert res.headers["x-preview-source"] == "cache"
    assert res.content == b"FRESH-FRAME"


def test_preview_429_when_semaphore_saturated(client, db_session, tmp_path, monkeypatch, preview_dir):
    from backend.routers import media as media_router

    movie = add_movie(db_session, make_video(tmp_path))
    monkeypatch.setattr(media_router, "get_video_duration", lambda _p: 100.0)
    monkeypatch.setattr(media_router, "resolve_binary", lambda *_a: "ffmpeg")
    monkeypatch.setattr(preview_cache, "PREVIEW_ACQUIRE_TIMEOUT", 0.01)

    assert preview_cache.PREVIEW_SEMAPHORE.acquire(blocking=False)
    assert preview_cache.PREVIEW_SEMAPHORE.acquire(blocking=False)
    try:
        res = client.get(f"/movies/{movie.id}/preview?t=5&w=160")
        assert res.status_code == 429
    finally:
        preview_cache.PREVIEW_SEMAPHORE.release()
        preview_cache.PREVIEW_SEMAPHORE.release()


def test_preview_cache_eviction_caps_files(preview_dir, monkeypatch):
    monkeypatch.setattr(preview_cache, "MAX_CACHE_FILES", 3)
    for i in range(5):
        preview_cache.put(1, float(i), 160, b"data")
        time.sleep(0.01)  # distinct mtimes → deterministic LRU order
    files = sorted(os.listdir(preview_dir))
    assert len(files) == 3
    assert f"m1_t{4.0:.2f}_w160.jpg" in files  # newest survives


def test_preview_cache_purge_movie(preview_dir):
    preview_cache.put(1, 1.0, 160, b"a")
    preview_cache.put(1, 2.0, 160, b"b")
    preview_cache.put(2, 1.0, 160, b"c")
    preview_cache.purge_movie(1)
    files = os.listdir(preview_dir)
    assert files == [f"m2_t{1.0:.2f}_w160.jpg"]


# ===========================================================================
# Pipeline wiring: when does a sprite job get enqueued?
# ===========================================================================

def make_info(**kw):
    from backend.media.probe import MediaInfo

    defaults = dict(
        container="mp4", vcodec="h264", profile="", pix_fmt="yuv420p",
        width=1280, height=720, bitrate=4_000_000, duration=100.0,
        acodec="aac", is_faststart=True, is_fragmented=False, ext=".mp4",
    )
    defaults.update(kw)
    return MediaInfo(**defaults)


def test_post_probe_action_none_enqueues_sprite(db_session, tmp_path):
    video = make_video(tmp_path, "ready.mp4")
    (tmp_path / "ready.jpg").write_bytes(b"j")  # thumbnail present — isolate sprite
    movie = add_movie(db_session, video)

    action = pipeline.schedule_post_probe(
        db_session, movie, make_info(), priority=Priority.IMPORT, batch_id="b9"
    )

    assert action == "none"
    jobs = jobs_for(db_session, movie.id)
    assert [j.type for j in jobs] == [JobType.SPRITE]
    assert jobs[0].priority == Priority.IMPORT
    assert jobs[0].batch_id == "b9"
    assert jobs[0].resource_class == ResourceClass.LIGHT


def test_post_probe_action_none_skips_fresh_sprite(db_session, tmp_path):
    video = make_video(tmp_path, "ready.mp4")
    (tmp_path / "ready.jpg").write_bytes(b"j")
    write_sprite_files(video)
    movie = add_movie(db_session, video)

    pipeline.schedule_post_probe(
        db_session, movie, make_info(), priority=Priority.IMPORT, batch_id="b9"
    )
    assert jobs_for(db_session, movie.id) == []


def test_post_probe_needs_optimize_defers_sprite(db_session, tmp_path):
    video = make_video(tmp_path, "hevc.mp4")
    (tmp_path / "hevc.jpg").write_bytes(b"j")
    movie = add_movie(db_session, video)

    pipeline.schedule_post_probe(
        db_session, movie, make_info(vcodec="hevc"), priority=Priority.IMPORT, batch_id="b9"
    )
    types = [j.type for j in jobs_for(db_session, movie.id)]
    assert types == [JobType.OPTIMIZE]  # sprite waits for the optimized output


def _run_optimize_with_result(db_engine, db_session, monkeypatch, movie, result):
    from backend.jobs import handlers
    from backend.services import optimize_service

    job = queue.enqueue(
        db_session, JobType.OPTIMIZE, movie_id=movie.id,
        priority=Priority.INTERACTIVE, batch_id="opt-batch",
    )
    monkeypatch.setattr(optimize_service, "_optimize_movie_once", lambda *_a, **_k: result)
    ctx = JobContext(
        engine=db_engine, job_id=job.id, job_type=JobType.OPTIMIZE,
        movie_id=movie.id, payload={},
    )
    return handlers.optimize_handler, ctx


def test_optimize_success_enqueues_sprite_with_inherited_batch(db_engine, db_session, tmp_path, monkeypatch):
    video = make_video(tmp_path)
    movie = add_movie(db_session, video)
    handler, ctx = _run_optimize_with_result(
        db_engine, db_session, monkeypatch, movie,
        {"ok": True, "action": "remux", "output_path": str(video), "overwritten": True},
    )
    handler(ctx)

    sprites = [j for j in jobs_for(db_session, movie.id) if j.type == JobType.SPRITE]
    assert len(sprites) == 1
    assert sprites[0].priority == Priority.INTERACTIVE
    assert sprites[0].batch_id == "opt-batch"
    assert sprites[0].resource_class == ResourceClass.LIGHT


def test_optimize_stopped_does_not_enqueue_sprite(db_engine, db_session, tmp_path, monkeypatch):
    movie = add_movie(db_session, make_video(tmp_path))
    handler, ctx = _run_optimize_with_result(
        db_engine, db_session, monkeypatch, movie,
        {"ok": False, "stopped": True, "details": "Stopped by user", "action": "transcode"},
    )
    handler(ctx)
    assert [j for j in jobs_for(db_session, movie.id) if j.type == JobType.SPRITE] == []


def test_optimize_failure_does_not_enqueue_sprite(db_engine, db_session, tmp_path, monkeypatch):
    movie = add_movie(db_session, make_video(tmp_path))
    handler, ctx = _run_optimize_with_result(
        db_engine, db_session, monkeypatch, movie,
        {"ok": False, "details": "encoder exploded", "action": "transcode"},
    )
    with pytest.raises(JobExecutionError):
        handler(ctx)
    assert [j for j in jobs_for(db_session, movie.id) if j.type == JobType.SPRITE] == []


def test_maybe_enqueue_sprite_guards(db_session, tmp_path):
    # Fresh sprite → skip; movie without a path → skip.
    video = make_video(tmp_path)
    write_sprite_files(video)
    movie = add_movie(db_session, video)
    assert pipeline.maybe_enqueue_sprite(db_session, movie, priority=0, batch_id=None) is None
    assert pipeline.maybe_enqueue_sprite(db_session, None, priority=0, batch_id=None) is None


# ===========================================================================
# Integration: real ffmpeg over a lavfi clip (skipped when unavailable)
# ===========================================================================

def _ffmpeg_available() -> bool:
    try:
        resolve_binary("FFMPEG_BIN", "ffmpeg")
        resolve_binary("FFPROBE_BIN", "ffprobe")
        return True
    except FileNotFoundError:
        return False


requires_ffmpeg = pytest.mark.skipif(
    not _ffmpeg_available(), reason="ffmpeg/ffprobe not resolvable"
)


@requires_ffmpeg
def test_generate_sprite_integration_lavfi(tmp_path):
    ffmpeg_bin = resolve_binary("FFMPEG_BIN", "ffmpeg")
    clip = str(tmp_path / "clip_10s.mp4")
    subprocess.run(
        [
            ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=10",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            clip,
        ],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )

    meta = sprite_service.generate_sprite(clip)

    # 10s → 10 one-second tiles in a single row; 320x240 → 160x120 tiles.
    assert (meta["count"], meta["cols"], meta["rows"]) == (10, 10, 1)
    assert meta["interval"] == pytest.approx(10.0 / 10, rel=0.1)
    assert meta["tile_width"] == 160 and meta["tile_height"] == 120
    jpg, _ = sprite_service.sprite_paths(clip)
    with Image.open(jpg) as sheet:
        assert sheet.size == (10 * 160, 120)
    assert sprite_service.is_sprite_fresh(clip) is True
    assert sprite_service.load_sprite_meta(clip) == meta
