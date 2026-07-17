"""
WP2 pipeline tests (T2.6): probe→follow-up wiring, the D7 optimize action
branches (incompatible-grows-kept / downscale size-check / non-mp4 path update),
backfill, and the new MovieRead / MovieDetailRead schema fields.

The ffmpeg layer is mocked throughout — no real transcode runs. The probe layer
is mocked by monkeypatching the module-level ``probe_media`` symbol that each
consumer imported.
"""

import os

import pytest
from sqlmodel import select

from backend.jobs import queue
from backend.jobs.context import JobContext, JobExecutionError, JobRequeue
from backend.jobs.models import Job, JobType, Priority, ResourceClass
from backend.media.capabilities import Capabilities
from backend.media.probe import MediaInfo
from backend.models import AppConfig, Movie
from backend.services import optimize_service, pipeline


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_info(
    *, ext=".mp4", vcodec="h264", pix_fmt="yuv420p", acodec="aac",
    faststart=True, fragmented=False, width=1280, height=720,
    bitrate=4_000_000, duration=100.0,
):
    """Build a MediaInfo; defaults describe a web-ready mp4 (action == none)."""
    return MediaInfo(
        container="mp4", vcodec=vcodec, profile="", pix_fmt=pix_fmt,
        width=width, height=height, bitrate=bitrate, duration=duration,
        acodec=acodec, is_faststart=faststart, is_fragmented=fragmented, ext=ext,
    )


def _seq(*items):
    """A probe stand-in returning ``items`` in order, then repeating the last."""
    box = {"i": 0}

    def probe(_path, *a, **k):
        idx = min(box["i"], len(items) - 1)
        box["i"] += 1
        return items[idx]

    return probe


def add_movie(session, path, **kw):
    movie = Movie(designation="X-001", filename=os.path.basename(str(path)), path=str(path), **kw)
    session.add(movie)
    session.commit()
    session.refresh(movie)
    return movie


def jobs_for(session, movie_id):
    return list(session.exec(select(Job).where(Job.movie_id == movie_id)).all())


@pytest.fixture()
def config_no_ssd(db_session):
    """Pin AppConfig so the transcode staging lands next to the source file."""
    cfg = AppConfig(id=1, use_ssd_tmp=False)
    db_session.add(cfg)
    db_session.commit()
    return cfg


# ===========================================================================
# schedule_post_probe — the probe→follow-up condition matrix
# ===========================================================================

def test_post_probe_web_ready_marks_ready_and_enqueues_thumbnail(db_session, tmp_path):
    video = tmp_path / "ready.mp4"
    video.write_bytes(b"x")
    movie = add_movie(db_session, video)

    action = pipeline.schedule_post_probe(
        db_session, movie, make_info(), priority=Priority.IMPORT, batch_id="b1"
    )

    assert action == "none"
    assert movie.web_ready is True
    assert movie.processing_state == "ready"
    types = sorted(j.type for j in jobs_for(db_session, movie.id))
    # no optimize; thumbnail because no .jpg; sprite because file is final (D10)
    assert types == [JobType.SPRITE, JobType.THUMBNAIL]


def test_post_probe_respects_disabled_thumbnail_preference(db_session, tmp_path):
    video = tmp_path / "ready.mp4"
    video.write_bytes(b"x")
    movie = add_movie(db_session, video)

    pipeline.schedule_post_probe(
        db_session,
        movie,
        make_info(),
        priority=Priority.IMPORT,
        batch_id="b1",
        generate_thumbnail=False,
    )

    assert [job.type for job in jobs_for(db_session, movie.id)] == [JobType.SPRITE]


def test_post_probe_transcode_enqueues_optimize_and_stays_queued(db_session, tmp_path):
    video = tmp_path / "hevc.mp4"
    video.write_bytes(b"x")
    (tmp_path / "hevc.jpg").write_bytes(b"j")  # thumbnail already present
    movie = add_movie(db_session, video)

    action = pipeline.schedule_post_probe(
        db_session, movie, make_info(vcodec="hevc"), priority=Priority.IMPORT, batch_id="b1"
    )

    assert action == "transcode"
    assert movie.web_ready is False
    assert movie.processing_state == "queued"
    jobs = jobs_for(db_session, movie.id)
    assert [j.type for j in jobs] == [JobType.OPTIMIZE]  # thumbnail skipped (exists)
    assert jobs[0].priority == Priority.IMPORT
    assert jobs[0].batch_id == "b1"


def test_post_probe_remux_enqueues_thumbnail_and_optimize(db_session, tmp_path):
    video = tmp_path / "notfast.mp4"
    video.write_bytes(b"x")
    movie = add_movie(db_session, video)

    action = pipeline.schedule_post_probe(
        db_session, movie, make_info(faststart=False), priority=Priority.BATCH, batch_id="b2"
    )

    assert action == "remux"
    # F4: a compatible file that only lacks faststart is playable NOW — web_ready
    # stays True even though an optimize job is enqueued and it is still queued.
    assert movie.web_ready is True
    assert movie.processing_state == "queued"
    types = sorted(j.type for j in jobs_for(db_session, movie.id))
    assert types == [JobType.OPTIMIZE, JobType.THUMBNAIL]


# ===========================================================================
# probe_handler — end to end with a fake probe
# ===========================================================================

def test_probe_handler_writes_media_info_and_enqueues_optimize(db_engine, db_session, tmp_path, monkeypatch):
    from backend.jobs import handlers

    video = tmp_path / "clip.mkv"
    video.write_bytes(b"x")
    movie = add_movie(db_session, video)
    job = queue.enqueue(
        db_session, JobType.PROBE, movie_id=movie.id, priority=Priority.IMPORT, batch_id="imp"
    )

    monkeypatch.setattr(handlers, "probe_media", lambda *_a, **_k: make_info(ext=".mkv", vcodec="hevc"))
    ctx = JobContext(engine=db_engine, job_id=job.id, job_type=JobType.PROBE, movie_id=movie.id, payload={})
    handlers.probe_handler(ctx)

    db_session.refresh(movie)
    assert movie.media_info and movie.media_info["vcodec"] == "hevc"
    assert movie.web_ready is False
    assert movie.processing_state == "queued"
    follow = sorted(j.type for j in jobs_for(db_session, movie.id) if j.type != JobType.PROBE)
    assert follow == [JobType.OPTIMIZE, JobType.THUMBNAIL]
    # Follow-ups inherit the probe job's priority + batch id.
    opt = next(j for j in jobs_for(db_session, movie.id) if j.type == JobType.OPTIMIZE)
    assert opt.priority == Priority.IMPORT and opt.batch_id == "imp"


def test_probe_handler_marks_failed_on_probe_error(db_engine, db_session, tmp_path, monkeypatch):
    from backend.jobs import handlers

    video = tmp_path / "bad.mp4"
    video.write_bytes(b"x")
    movie = add_movie(db_session, video)
    job = queue.enqueue(db_session, JobType.PROBE, movie_id=movie.id)

    def boom(*_a, **_k):
        raise RuntimeError("ffprobe exploded")

    monkeypatch.setattr(handlers, "probe_media", boom)
    ctx = JobContext(engine=db_engine, job_id=job.id, job_type=JobType.PROBE, movie_id=movie.id, payload={})

    with pytest.raises(JobExecutionError):
        handlers.probe_handler(ctx)

    db_session.refresh(movie)
    assert movie.processing_state == "failed"
    assert "probe failed" in (movie.last_error or "")


# ===========================================================================
# F2: a handler exception always lands the movie in a terminal state
# ===========================================================================

def test_probe_handler_missing_file_marks_failed_and_raises(db_engine, db_session, tmp_path):
    from backend.jobs import handlers

    movie = add_movie(db_session, tmp_path / "gone.mp4")  # file never created
    job = queue.enqueue(db_session, JobType.PROBE, movie_id=movie.id)
    ctx = JobContext(engine=db_engine, job_id=job.id, job_type=JobType.PROBE, movie_id=movie.id, payload={})

    with pytest.raises(JobExecutionError):
        handlers.probe_handler(ctx)

    db_session.refresh(movie)
    assert movie.processing_state == "failed"
    assert "Video file not found" in (movie.last_error or "")


def test_optimize_handler_missing_file_marks_failed_and_raises(db_engine, db_session, tmp_path):
    from backend.jobs import handlers

    movie = add_movie(db_session, tmp_path / "gone.mp4")  # file never created
    job = queue.enqueue(db_session, JobType.OPTIMIZE, movie_id=movie.id)
    ctx = JobContext(engine=db_engine, job_id=job.id, job_type=JobType.OPTIMIZE, movie_id=movie.id, payload={})

    with pytest.raises(JobExecutionError):
        handlers.optimize_handler(ctx)

    db_session.refresh(movie)
    assert movie.processing_state == "failed"
    assert "Video file not found" in (movie.last_error or "")


def test_optimize_handler_missing_movie_row_just_reraises(db_engine, db_session):
    from backend.jobs import handlers

    # movie_id points at a row that does not exist — nothing to mark, re-raise.
    job = queue.enqueue(db_session, JobType.OPTIMIZE, movie_id=9999)
    ctx = JobContext(engine=db_engine, job_id=job.id, job_type=JobType.OPTIMIZE, movie_id=9999, payload={})

    with pytest.raises(JobExecutionError):
        handlers.optimize_handler(ctx)


# ===========================================================================
# _optimize_movie_once — D7 action branches (mocked ffmpeg)
# ===========================================================================

def _mock_transcode(monkeypatch, out_size: int):
    """Make ``_transcode_optimized`` write an ``out_size``-byte mp4 and succeed."""
    def fake(in_path, out_path, source_info=None, job_id=None, stop_checker=None, force_x264=False):
        with open(out_path, "wb") as fh:
            fh.write(b"y" * out_size)
        return True, ""

    monkeypatch.setattr(optimize_service, "_transcode_optimized", fake)


def _mock_recycle(monkeypatch):
    monkeypatch.setattr(optimize_service, "recycle_path", lambda p: (os.remove(p) if os.path.exists(p) else None))


def test_transcode_incompatible_kept_even_when_larger_and_updates_path(
    db_session, config_no_ssd, tmp_path, monkeypatch
):
    # (a) + (b): a non-mp4, browser-incompatible source is transcoded; the result
    # is KEPT even though it is larger, written as <base>.mp4, the original is
    # recycled and the movie is repointed at the new file.
    source = tmp_path / "movie.avi"
    source.write_bytes(b"x" * 10)
    movie = add_movie(db_session, source)

    monkeypatch.setattr(
        optimize_service, "probe_media",
        _seq(make_info(ext=".avi", vcodec="mpeg4", acodec="ac3"), make_info(ext=".mp4")),
    )
    _mock_transcode(monkeypatch, out_size=5000)  # larger than the 10-byte source
    _mock_recycle(monkeypatch)

    result = optimize_service._optimize_movie_once(db_session, movie)

    assert result["ok"] is True
    assert result["overwritten"] is False
    expected = str(tmp_path / "movie.mp4")
    assert movie.path == expected and movie.filename == "movie.mp4"
    assert os.path.exists(expected)
    assert not os.path.exists(str(source))  # original recycled
    assert movie.web_ready is True and movie.processing_state == "ready"


def test_downscale_skips_when_not_smaller_and_keeps_original(
    db_session, config_no_ssd, tmp_path, monkeypatch
):
    # Compatible but oversized (needs downscale): a transcode that does NOT
    # shrink the file is skipped and the (already-playable) original kept.
    source = tmp_path / "big.mp4"
    source.write_bytes(b"x" * 5000)
    movie = add_movie(db_session, source)

    monkeypatch.setattr(optimize_service, "probe_media", _seq(make_info(width=3840, height=2160)))
    _mock_transcode(monkeypatch, out_size=6000)  # not smaller → skip
    _mock_recycle(monkeypatch)

    result = optimize_service._optimize_movie_once(db_session, movie)

    assert result["ok"] is True
    assert result["details"] == "Optimization skipped: size not reduced"
    assert movie.path == str(source)
    assert source.read_bytes() == b"x" * 5000  # untouched
    assert movie.web_ready is True and movie.processing_state == "ready"


def test_downscale_replaces_in_place_when_smaller(
    db_session, config_no_ssd, tmp_path, monkeypatch
):
    source = tmp_path / "big.mp4"
    source.write_bytes(b"x" * 5000)
    movie = add_movie(db_session, source)

    monkeypatch.setattr(
        optimize_service, "probe_media",
        _seq(make_info(width=3840, height=2160), make_info()),
    )
    _mock_transcode(monkeypatch, out_size=100)  # smaller → replace
    _mock_recycle(monkeypatch)

    result = optimize_service._optimize_movie_once(db_session, movie)

    assert result["ok"] is True
    assert result["overwritten"] is True
    assert movie.path == str(source)  # in place
    assert os.path.getsize(str(source)) == 100
    assert movie.web_ready is True and movie.processing_state == "ready"


def test_remux_branch_reprobes_and_marks_ready(db_session, config_no_ssd, tmp_path, monkeypatch):
    source = tmp_path / "notfast.mp4"
    source.write_bytes(b"x" * 100)
    movie = add_movie(db_session, source)

    monkeypatch.setattr(
        optimize_service, "probe_media",
        _seq(make_info(faststart=False), make_info()),
    )
    monkeypatch.setattr(
        optimize_service, "_run_faststart_remux",
        lambda in_path, overwrite=True, source_info=None, job_id=None, stop_checker=None: (
            True, in_path, "Completed"
        ),
    )

    result = optimize_service._optimize_movie_once(db_session, movie)

    assert result["ok"] is True
    assert result["action"] == "faststart"
    assert result["overwritten"] is True
    assert movie.web_ready is True and movie.processing_state == "ready"


def test_none_branch_no_ffmpeg_marks_ready(db_session, config_no_ssd, tmp_path, monkeypatch):
    source = tmp_path / "ok.mp4"
    source.write_bytes(b"x" * 100)
    movie = add_movie(db_session, source)

    monkeypatch.setattr(optimize_service, "probe_media", _seq(make_info()))

    def fail(*_a, **_k):  # ensure no transcode is attempted
        raise AssertionError("no transcode expected for action=none")

    monkeypatch.setattr(optimize_service, "_transcode_optimized", fail)

    result = optimize_service._optimize_movie_once(db_session, movie)

    assert result["ok"] is True
    assert result["details"] == "No optimization needed"
    assert movie.web_ready is True and movie.processing_state == "ready"


# ===========================================================================
# F4: web_ready = browser compatibility (faststart / downscale are not gates)
# ===========================================================================

def test_remux_failure_keeps_web_ready_when_file_compatible(
    db_session, config_no_ssd, tmp_path, monkeypatch
):
    # A compatible mp4 that only lacks faststart: the remux fails, but the file
    # was already playable, so web_ready stays True while the failure is recorded.
    source = tmp_path / "notfast.mp4"
    source.write_bytes(b"x" * 100)
    movie = add_movie(db_session, source, web_ready=True, processing_state="queued")

    monkeypatch.setattr(optimize_service, "probe_media", _seq(make_info(faststart=False)))
    monkeypatch.setattr(
        optimize_service, "_run_faststart_remux",
        lambda in_path, overwrite=True, source_info=None, job_id=None, stop_checker=None: (
            False, "", "ffmpeg failed: boom"
        ),
    )

    result = optimize_service._optimize_movie_once(db_session, movie)

    assert result["ok"] is False
    assert movie.web_ready is True  # still playable
    assert movie.processing_state == "failed"
    assert "boom" in (movie.last_error or "")


def test_transcode_failure_incompatible_marks_not_web_ready(
    db_session, config_no_ssd, tmp_path, monkeypatch
):
    # A browser-incompatible file whose transcode fails is genuinely not playable.
    source = tmp_path / "movie.avi"
    source.write_bytes(b"x" * 100)
    movie = add_movie(db_session, source, web_ready=False, processing_state="queued")

    monkeypatch.setattr(
        optimize_service, "probe_media",
        _seq(make_info(ext=".avi", vcodec="mpeg4", acodec="ac3")),
    )
    monkeypatch.setattr(
        optimize_service, "_transcode_optimized",
        lambda in_path, out_path, source_info=None, job_id=None, stop_checker=None, force_x264=False: (False, "boom"),
    )

    result = optimize_service._optimize_movie_once(db_session, movie)

    assert result["ok"] is False
    assert movie.web_ready is False
    assert movie.processing_state == "failed"
    assert "boom" in (movie.last_error or "")


# ===========================================================================
# F5: the auto pipeline enqueues optimize for downscale-only (compatible 4K)
# ===========================================================================

def test_post_probe_downscale_only_enqueues_optimize_and_stays_playable(db_session, tmp_path):
    video = tmp_path / "uhd.mp4"
    video.write_bytes(b"x")
    (tmp_path / "uhd.jpg").write_bytes(b"j")  # thumbnail present — isolate optimize
    movie = add_movie(db_session, video)

    # Compatible + faststart (action == none) but 4K → downscale overlay only.
    info = make_info(width=3840, height=2160)
    action = pipeline.schedule_post_probe(
        db_session, movie, info, priority=Priority.IMPORT, batch_id="b3"
    )

    assert action == "none"  # base action is none; downscale is the overlay
    assert movie.web_ready is True  # compatible → playable now
    assert movie.processing_state == "queued"
    types = [j.type for j in jobs_for(db_session, movie.id)]
    assert types == [JobType.OPTIMIZE]  # F5: optimize enqueued despite action==none


# ===========================================================================
# F3: a cancelled optimize is not treated as a failure
# ===========================================================================

def test_optimize_stopped_mid_transcode_does_not_mark_movie_failed(
    db_session, config_no_ssd, tmp_path, monkeypatch
):
    source = tmp_path / "movie.avi"
    source.write_bytes(b"x" * 100)
    movie = add_movie(db_session, source, web_ready=False, processing_state="processing")

    monkeypatch.setattr(
        optimize_service, "probe_media",
        _seq(make_info(ext=".avi", vcodec="mpeg4", acodec="ac3")),
    )
    # The ladder reports a user cancel (STOPPED_BY_USER) rather than a failure.
    monkeypatch.setattr(
        optimize_service, "_transcode_optimized",
        lambda in_path, out_path, source_info=None, job_id=None, stop_checker=None, force_x264=False: (
            False, optimize_service.STOPPED_BY_USER
        ),
    )

    result = optimize_service._optimize_movie_once(
        db_session, movie, stop_checker=lambda: False
    )

    assert result["stopped"] is True
    assert result["ok"] is False
    # The cancel path owns the movie state — the optimize must NOT mark it failed.
    assert movie.processing_state != "failed"


# ===========================================================================
# F1: NVENC-exhausted x264 fallback requeues into CPU_HEAVY (not inline in GPU)
# ===========================================================================

def test_optimize_handler_requeues_on_nvenc_exhausted_signal(
    db_engine, db_session, config_no_ssd, tmp_path, monkeypatch
):
    from backend.jobs import handlers

    source = tmp_path / "movie.avi"
    source.write_bytes(b"x" * 100)
    movie = add_movie(db_session, source, web_ready=False, processing_state="processing")
    job = queue.enqueue(
        db_session, JobType.OPTIMIZE, movie_id=movie.id, resource_class=ResourceClass.GPU
    )

    monkeypatch.setattr(
        optimize_service, "probe_media",
        _seq(make_info(ext=".avi", vcodec="mpeg4", acodec="ac3")),
    )
    # The ladder reports "NVENC exhausted, requeue me" instead of a failure.
    monkeypatch.setattr(
        optimize_service, "_transcode_optimized",
        lambda *a, **k: (False, f"{optimize_service.REQUEUE_FOR_X264}: nvenc boom"),
    )

    ctx = JobContext(engine=db_engine, job_id=job.id, job_type=JobType.OPTIMIZE, movie_id=movie.id, payload={})
    with pytest.raises(JobRequeue) as ei:
        handlers.optimize_handler(ctx)

    assert ei.value.new_resource_class == ResourceClass.CPU_HEAVY
    assert ei.value.payload_updates["force_x264"] is True
    assert "nvenc boom" in ei.value.payload_updates["fallback_reason"]
    # Requeue is neither success nor failure — the movie must NOT be marked failed.
    db_session.refresh(movie)
    assert movie.processing_state != "failed"


def test_optimize_handler_force_x264_runs_inline_without_requeue(
    db_engine, db_session, config_no_ssd, tmp_path, monkeypatch
):
    from backend.jobs import handlers

    source = tmp_path / "movie.avi"
    source.write_bytes(b"x" * 100)
    movie = add_movie(db_session, source, web_ready=False, processing_state="processing")
    job = queue.enqueue(
        db_session, JobType.OPTIMIZE, movie_id=movie.id, resource_class=ResourceClass.CPU_HEAVY,
        payload={"force_x264": True},
    )

    monkeypatch.setattr(
        optimize_service, "probe_media",
        _seq(make_info(ext=".avi", vcodec="mpeg4", acodec="ac3"), make_info(ext=".mp4")),
    )
    _mock_recycle(monkeypatch)

    captured = {}

    def fake_transcode(in_path, out_path, source_info=None, job_id=None, stop_checker=None, force_x264=False):
        captured["force_x264"] = force_x264
        with open(out_path, "wb") as fh:
            fh.write(b"y" * 50)
        return True, ""

    monkeypatch.setattr(optimize_service, "_transcode_optimized", fake_transcode)

    ctx = JobContext(
        engine=db_engine, job_id=job.id, job_type=JobType.OPTIMIZE,
        movie_id=movie.id, payload={"force_x264": True},
    )
    handlers.optimize_handler(ctx)  # must NOT raise JobRequeue

    assert captured["force_x264"] is True  # payload flag threaded into the ladder
    db_session.refresh(movie)
    assert movie.processing_state == "ready"


# ===========================================================================
# Backfill endpoint (T2.4)
# ===========================================================================

def test_backfill_probe_only_null_media_info(client, db_session, tmp_path):
    probed = add_movie(db_session, tmp_path / "a.mp4", media_info={"vcodec": "h264"})
    unprobed = add_movie(db_session, tmp_path / "b.mp4")

    body = client.post("/movies/backfill-probe").json()

    assert body["enqueued"] == 1
    assert body["batch_id"]
    probe_jobs = [j for j in jobs_for(db_session, unprobed.id) if j.type == JobType.PROBE]
    assert len(probe_jobs) == 1
    db_session.refresh(unprobed)
    assert unprobed.processing_state == "queued"
    assert not jobs_for(db_session, probed.id)  # already probed → skipped


def test_backfill_probe_force_reprobes_all(client, db_session, tmp_path):
    add_movie(db_session, tmp_path / "a.mp4", media_info={"vcodec": "h264"})
    add_movie(db_session, tmp_path / "b.mp4")

    body = client.post("/movies/backfill-probe?force=true").json()

    assert body["enqueued"] == 2


# ===========================================================================
# Schema (T2.1): MovieRead vs MovieDetailRead
# ===========================================================================

def test_movie_list_exposes_state_fields_but_not_media_info(client, db_session, tmp_path):
    add_movie(
        db_session, tmp_path / "s.mp4",
        web_ready=True, processing_state="ready", media_info={"vcodec": "h264"},
    )
    items = client.get("/movies").json()
    assert items
    item = items[0]
    for field in ("web_ready", "processing_state", "last_error"):
        assert field in item
    assert "media_info" not in item


def test_movie_detail_includes_media_info(client, db_session, tmp_path):
    movie = add_movie(
        db_session, tmp_path / "d.mp4",
        web_ready=False, processing_state="queued", media_info={"vcodec": "hevc"},
    )
    detail = client.get(f"/movies/{movie.id}").json()
    assert detail["media_info"] == {"vcodec": "hevc"}
    assert detail["processing_state"] == "queued"
    assert detail["web_ready"] is False


# ===========================================================================
# WP3 T3.1: enqueue resource-class decision (transcode + no NVENC → CPU_HEAVY)
# ===========================================================================

_NVENC = Capabilities(has_nvenc=True, has_nvdec=True, has_scale_cuda=True, detail="")
_NO_NVENC = Capabilities(has_nvenc=False, has_nvdec=False, has_scale_cuda=False, detail="")


def _pin_caps(monkeypatch, caps):
    monkeypatch.setattr(pipeline, "detect_capabilities", lambda *a, **k: caps)


def test_resource_class_transcode_no_nvenc_is_cpu_heavy(monkeypatch):
    _pin_caps(monkeypatch, _NO_NVENC)
    info = make_info(ext=".avi", vcodec="mpeg4", acodec="ac3")  # incompatible → transcode
    assert pipeline.optimize_resource_class(info) == ResourceClass.CPU_HEAVY


def test_resource_class_transcode_with_nvenc_is_gpu(monkeypatch):
    _pin_caps(monkeypatch, _NVENC)
    info = make_info(ext=".avi", vcodec="mpeg4", acodec="ac3")
    assert pipeline.optimize_resource_class(info) == ResourceClass.GPU


def test_resource_class_downscale_only_no_nvenc_is_cpu_heavy(monkeypatch):
    _pin_caps(monkeypatch, _NO_NVENC)
    info = make_info(width=3840, height=2160)  # compatible but 4K → downscale transcode
    assert pipeline.optimize_resource_class(info) == ResourceClass.CPU_HEAVY


def test_resource_class_remux_stays_gpu_even_without_nvenc(monkeypatch):
    _pin_caps(monkeypatch, _NO_NVENC)
    info = make_info(faststart=False)  # compatible, only needs remux (no encode)
    assert pipeline.optimize_resource_class(info) == ResourceClass.GPU


def test_resource_class_none_and_unprobed_are_gpu(monkeypatch):
    _pin_caps(monkeypatch, _NO_NVENC)
    assert pipeline.optimize_resource_class(make_info()) == ResourceClass.GPU
    assert pipeline.optimize_resource_class(None) == ResourceClass.GPU


def test_post_probe_transcode_no_nvenc_enqueues_cpu_heavy_optimize(db_session, tmp_path, monkeypatch):
    _pin_caps(monkeypatch, _NO_NVENC)
    video = tmp_path / "hevc.mp4"
    video.write_bytes(b"x")
    (tmp_path / "hevc.jpg").write_bytes(b"j")  # thumbnail present — isolate optimize
    movie = add_movie(db_session, video)

    pipeline.schedule_post_probe(
        db_session, movie, make_info(vcodec="hevc"), priority=Priority.IMPORT, batch_id="b"
    )

    opt = next(j for j in jobs_for(db_session, movie.id) if j.type == JobType.OPTIMIZE)
    assert opt.resource_class == ResourceClass.CPU_HEAVY


def test_resource_class_for_movie_rebuilds_media_info(db_session, tmp_path, monkeypatch):
    _pin_caps(monkeypatch, _NO_NVENC)
    info = make_info(ext=".avi", vcodec="mpeg4", acodec="ac3")
    from dataclasses import asdict

    movie = add_movie(db_session, tmp_path / "m.avi", media_info=asdict(info))
    assert pipeline.optimize_resource_class_for_movie(movie) == ResourceClass.CPU_HEAVY

    bare = add_movie(db_session, tmp_path / "n.avi")  # never probed
    assert pipeline.optimize_resource_class_for_movie(bare) == ResourceClass.GPU


# ===========================================================================
# F2: faststart enqueue resource routing (mp4/non-mp4 × NVENC/no-NVENC)
# ===========================================================================

def test_faststart_resource_class_mp4_is_light_regardless_of_nvenc(monkeypatch):
    # An mp4 faststart is a stream-copy moov relocation → LIGHT, NVENC or not.
    _pin_caps(monkeypatch, _NVENC)
    assert pipeline.faststart_resource_class("movie.mp4") == ResourceClass.LIGHT
    _pin_caps(monkeypatch, _NO_NVENC)
    assert pipeline.faststart_resource_class("movie.mp4") == ResourceClass.LIGHT


def test_faststart_resource_class_nonmp4_with_nvenc_is_gpu(monkeypatch):
    _pin_caps(monkeypatch, _NVENC)
    assert pipeline.faststart_resource_class("movie.avi") == ResourceClass.GPU


def test_faststart_resource_class_nonmp4_no_nvenc_is_cpu_heavy(monkeypatch):
    _pin_caps(monkeypatch, _NO_NVENC)
    assert pipeline.faststart_resource_class("movie.mkv") == ResourceClass.CPU_HEAVY


def test_faststart_resource_class_accepts_movie_object(db_session, tmp_path, monkeypatch):
    _pin_caps(monkeypatch, _NVENC)
    mp4 = add_movie(db_session, tmp_path / "a.mp4")
    mkv = add_movie(db_session, tmp_path / "b.mkv")
    assert pipeline.faststart_resource_class(mp4) == ResourceClass.LIGHT
    assert pipeline.faststart_resource_class(mkv) == ResourceClass.GPU


def test_faststart_endpoint_routes_nonmp4_to_gpu_with_nvenc(client, db_session, tmp_path, monkeypatch):
    # POST /movies/{id}/faststart wires faststart_resource_class into the job.
    monkeypatch.setattr("backend.services.pipeline.detect_capabilities", lambda *a, **k: _NVENC)
    movie = add_movie(db_session, tmp_path / "clip.mkv")
    resp = client.post(f"/movies/{movie.id}/faststart")
    job_id = resp.json()["job_id"]
    job = next(j for j in jobs_for(db_session, movie.id) if j.id == job_id)
    assert job.type == JobType.FASTSTART
    assert job.resource_class == ResourceClass.GPU
