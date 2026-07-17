"""
Media router — thumbnail / preview / sprite / diagnose / faststart-probe plus
the media-processing job endpoints (thumbnail generation, optimize, faststart).

Split out of ``routers/movies.py`` in WP4 T4.1; every URL keeps its historical
``/movies`` prefix. Registered **before** the movies router in ``main.py`` so
literal paths (``/movies/generation-status`` etc.) win over ``/{movie_id}``.
"""

import logging
import os
import subprocess

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlmodel import Session, select

from backend.database import get_session
from backend.jobs import compat
from backend.jobs.models import JobType, Priority
from backend.jobs.queue import enqueue, enqueue_batch
from backend.jobs.scheduler import notify_scheduler
from backend.media.ffmpeg import build_preview_frame_cmd, resolve_binary
from backend.media.probe import first_video_stream, run_ffprobe
from backend.models import Movie
from backend.services import preview_cache, sprite_service
from backend.services.optimize_service import faststart_merge_task
from backend.services.pipeline import (
    faststart_resource_class,
    optimize_resource_class_for_movie,
)
from backend.services.status_manager import StatusManager
from backend.services.thumbnail_service import (
    get_thumbnail_path,
    movie_ids_needing_thumbnails,
)
from backend.utils.mp4_atoms import is_probably_faststart_mp4, mp4_top_level_atom_summary
from backend.utils.video import get_video_duration

router = APIRouter(prefix="/movies", tags=["movies"])
logger = logging.getLogger("moviegentleman.media")


# ===================================================================
# Thumbnail generation (batch + status; must be before /{movie_id})
# ===================================================================

@router.get("/generation-status")
def get_generation_status(session: Session = Depends(get_session)):
    return compat.generation_status(session)


@router.post("/generate-thumbnails/stop")
def stop_generate_thumbnails(session: Session = Depends(get_session)):
    compat.cancel_batches(session, JobType.THUMBNAIL)
    return {"ok": True}


@router.post("/generate-thumbnails")
def trigger_generate_thumbnails(force: bool = False, session: Session = Depends(get_session)):
    movie_ids = movie_ids_needing_thumbnails(session, force)
    jobs = enqueue_batch(
        session, JobType.THUMBNAIL, movie_ids, priority=Priority.BATCH, payload={"force": force}
    )
    notify_scheduler()
    batch_id = jobs[0].batch_id if jobs else None
    return {"message": "Started generation task", "batch_id": batch_id, "count": len(jobs)}


# --- Optimize batch/status (must be above /{movie_id}) ---

@router.get("/optimize/batch-status")
def get_optimize_batch_status(session: Session = Depends(get_session)):
    return compat.optimize_batch_status(session)


@router.post("/optimize/batch-stop")
def stop_optimize_batch(session: Session = Depends(get_session)):
    compat.cancel_batches(session, JobType.OPTIMIZE)
    return {"ok": True}


@router.post("/optimize/batch")
def optimize_batch(session: Session = Depends(get_session)):
    movie_ids = [int(x) for x in session.exec(select(Movie.id)).all() if x is not None]
    jobs = enqueue_batch(
        session, JobType.OPTIMIZE, movie_ids, priority=Priority.BATCH,
        resource_class_for=lambda mid: optimize_resource_class_for_movie(session.get(Movie, mid)),
    )
    notify_scheduler()
    batch_id = jobs[0].batch_id if jobs else None
    return {"ok": True, "message": "Optimize batch queued", "batch_id": batch_id, "count": len(jobs)}


# --- Faststart batch/status (must be above /{movie_id}) ---

@router.get("/faststart/batch-status")
def get_faststart_batch_status(session: Session = Depends(get_session)):
    return compat.faststart_batch_status(session)


@router.post("/faststart/batch")
def trigger_faststart_batch(overwrite: bool = True, session: Session = Depends(get_session)):
    movie_ids = [int(x) for x in session.exec(select(Movie.id)).all() if x is not None]
    jobs = enqueue_batch(
        session, JobType.FASTSTART, movie_ids, priority=Priority.BATCH,
        payload={"overwrite": overwrite},
        resource_class_for=lambda mid: faststart_resource_class(session.get(Movie, mid)),
    )
    notify_scheduler()
    batch_id = jobs[0].batch_id if jobs else None
    return {"message": "Faststart batch queued", "batch_id": batch_id, "count": len(jobs)}


@router.get("/faststart/merge-status")
def get_faststart_merge_status():
    return StatusManager.get().faststart_merge.to_dict()


@router.post("/faststart/merge")
def trigger_faststart_merge(background_tasks: BackgroundTasks):
    sm = StatusManager.get()
    if sm.faststart_merge.is_running:
        return {"message": "Faststart merge already running"}
    background_tasks.add_task(faststart_merge_task)
    return {"message": "Started faststart merge"}


# ===================================================================
# Per-movie processing endpoints
# ===================================================================

@router.get("/{movie_id}/thumbnail-generation-status")
def get_thumbnail_generation_status(movie_id: int, session: Session = Depends(get_session)):
    return compat.thumbnail_item_status(session, movie_id)


@router.post("/{movie_id}/generate-thumbnail")
def trigger_generate_thumbnail_single(
    movie_id: int, force: bool = False, session: Session = Depends(get_session)
):
    job = enqueue(
        session, JobType.THUMBNAIL, movie_id=movie_id,
        priority=Priority.INTERACTIVE, payload={"force": force},
    )
    notify_scheduler()
    return {"message": "Started thumbnail generation", "job_id": job.id}


@router.get("/{movie_id}/optimize-status")
def get_optimize_status(movie_id: int, session: Session = Depends(get_session)):
    return compat.optimize_item_status(session, movie_id)


@router.post("/{movie_id}/optimize")
def optimize_movie(movie_id: int, session: Session = Depends(get_session)):
    resource_class = optimize_resource_class_for_movie(session.get(Movie, movie_id))
    job = enqueue(
        session, JobType.OPTIMIZE, movie_id=movie_id,
        priority=Priority.INTERACTIVE, resource_class=resource_class,
    )
    notify_scheduler()
    return {"ok": True, "message": "Optimize queued", "job_id": job.id}


@router.get("/{movie_id}/faststart-status")
def get_faststart_status(movie_id: int, session: Session = Depends(get_session)):
    return compat.faststart_item_status(session, movie_id)


@router.post("/{movie_id}/faststart")
def trigger_faststart_remux(movie_id: int, overwrite: bool = True, session: Session = Depends(get_session)):
    resource_class = faststart_resource_class(session.get(Movie, movie_id))
    job = enqueue(
        session, JobType.FASTSTART, movie_id=movie_id, priority=Priority.INTERACTIVE,
        resource_class=resource_class, payload={"overwrite": overwrite},
    )
    notify_scheduler()
    return {"message": "Faststart remux queued", "job_id": job.id}


# ===================================================================
# Media serving / inspection
# ===================================================================

@router.get("/{movie_id}/thumbnail")
def get_thumbnail(movie_id: int, session: Session = Depends(get_session)):
    movie = session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    path = get_thumbnail_path(movie)
    if not path:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(path)


@router.get("/{movie_id}/faststart-probe")
def faststart_probe(movie_id: int, session: Session = Depends(get_session)):
    movie = session.get(Movie, movie_id)
    if not movie or not movie.path:
        raise HTTPException(status_code=404, detail="Movie not found")
    path = movie.path
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Video file not found")

    _, ext = os.path.splitext(path)
    is_mp4 = ext.lower() == ".mp4"
    is_faststart = True
    moov_offset = mdat_offset = moof_offset = sidx_offset = mfra_offset = None
    is_fragmented = False
    if is_mp4:
        summary = mp4_top_level_atom_summary(path)
        moov_offset = summary.get("moov_offset")
        mdat_offset = summary.get("mdat_offset")
        moof_offset = summary.get("moof_offset")
        sidx_offset = summary.get("sidx_offset")
        mfra_offset = summary.get("mfra_offset")
        is_fragmented = bool(summary.get("is_fragmented"))
        is_faststart = is_probably_faststart_mp4(path)

    return {
        "is_mp4": is_mp4,
        "is_faststart": is_faststart,
        "is_fragmented": is_fragmented,
        "needs_remux": bool((not is_mp4) or (not is_faststart) or is_fragmented),
        "moov_offset": moov_offset,
        "mdat_offset": mdat_offset,
        "moof_offset": moof_offset,
        "sidx_offset": sidx_offset,
        "mfra_offset": mfra_offset,
    }


@router.get("/{movie_id}/sprite")
def get_sprite_sheet(movie_id: int, session: Session = Depends(get_session)):
    """Serve the D10 hover-preview sprite sheet (404 until generated)."""
    movie = session.get(Movie, movie_id)
    if not movie or not movie.path:
        raise HTTPException(status_code=404, detail="Movie not found")
    jpg_path = sprite_service.sprite_jpg_path(movie.path)
    if not os.path.exists(jpg_path):
        raise HTTPException(status_code=404, detail="Sprite not generated")
    return FileResponse(
        jpg_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/{movie_id}/sprite-meta")
def get_sprite_meta(movie_id: int, response: Response, session: Session = Depends(get_session)):
    """Serve the sprite JSON index (grid geometry; 404 until generated).

    ``Cache-Control: no-cache`` keeps the meta fresh so a regenerated sheet's new
    ``generated_at`` is seen; the jpg itself stays long-cached and is busted via
    the ``?v=<generated_at>`` version parameter the frontend appends (F3).
    """
    movie = session.get(Movie, movie_id)
    if not movie or not movie.path:
        raise HTTPException(status_code=404, detail="Movie not found")
    meta = sprite_service.load_sprite_meta(movie.path)
    if meta is None:
        raise HTTPException(status_code=404, detail="Sprite not generated")
    response.headers["Cache-Control"] = "no-cache"
    return meta


@router.get("/{movie_id}/preview")
def get_preview_thumbnail(
    movie_id: int,
    t: float = Query(0.0, ge=0.0),
    w: int = Query(160, ge=64, le=512),
    session: Session = Depends(get_session),
):
    """Single-frame hover preview — the fallback for movies without a sprite.

    Spawning ffmpeg per hover is expensive, so this path is throttled (at most
    ``preview_cache.PREVIEW_CONCURRENCY`` concurrent extractions; brief wait
    then 429 — the frontend simply skips the frame) and backed by a disk LRU
    cache keyed on the timestamp snapped to a sprite-equivalent grid, so
    scrubbing re-serves a small set of frames instead of re-extracting.
    """
    movie = session.get(Movie, movie_id)
    if not movie or not movie.path:
        raise HTTPException(status_code=404, detail="Movie not found")
    path = movie.path
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Video file not found")

    duration = get_video_duration(path)
    if duration <= 0:
        raise HTTPException(status_code=400, detail="Video duration unavailable")

    ts = preview_cache.snap_time(float(t), duration)

    cached = preview_cache.get(movie_id, ts, w)
    if cached is not None:
        return Response(
            content=cached,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400", "X-Preview-Source": "cache"},
        )

    try:
        ffmpeg_bin = resolve_binary("FFMPEG_BIN", "ffmpeg")
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail="ffmpeg not available")

    if not preview_cache.PREVIEW_SEMAPHORE.acquire(timeout=preview_cache.PREVIEW_ACQUIRE_TIMEOUT):
        raise HTTPException(status_code=429, detail="Too many concurrent preview extractions")
    try:
        cmd = build_preview_frame_cmd(ffmpeg_bin, path, ts, w)
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    finally:
        preview_cache.PREVIEW_SEMAPHORE.release()
    if result.returncode != 0 or not result.stdout:
        raise HTTPException(status_code=500, detail="Preview generation failed")

    preview_cache.put(movie_id, ts, w, result.stdout)
    return Response(
        content=result.stdout,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400", "X-Preview-Source": "ffmpeg"},
    )


@router.get("/{movie_id}/diagnose")
def diagnose_movie(movie_id: int, session: Session = Depends(get_session)):
    movie = session.get(Movie, movie_id)
    if not movie or not movie.path:
        raise HTTPException(status_code=404, detail="Movie not found")
    path = movie.path
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Video file not found")

    _, ext = os.path.splitext(path)
    is_mp4 = ext.lower() == ".mp4"
    summary = mp4_top_level_atom_summary(path) if is_mp4 else {}
    is_fragmented = bool(summary.get("is_fragmented")) if is_mp4 else False
    is_faststart_val = is_probably_faststart_mp4(path) if is_mp4 else False
    needs_faststart = is_mp4 and (not is_faststart_val or is_fragmented)

    try:
        ffprobe_bin = resolve_binary("FFPROBE_BIN", "ffprobe")
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail="ffprobe not available")

    try:
        payload = run_ffprobe(path, ffprobe_bin)
    except Exception:
        raise HTTPException(status_code=500, detail="ffprobe failed")

    stream = first_video_stream(payload)
    fmt = payload.get("format") or {}

    codec = (stream.get("codec_name") or "").lower()
    avg_fps = stream.get("avg_frame_rate")
    r_fps = stream.get("r_frame_rate")
    bitrate = stream.get("bit_rate") or fmt.get("bit_rate")
    format_name = fmt.get("format_name") or ""
    duration = fmt.get("duration")

    issues = []
    if needs_faststart:
        issues.append({"code": "faststart", "message": "MP4 is not optimized for streaming (moov atom not at front).", "fixable": True})
    if is_fragmented:
        issues.append({"code": "fragmented", "message": "Fragmented MP4 can cause extra buffering in browsers.", "fixable": True})
    if codec in {"hevc", "h265"}:
        issues.append({"code": "hevc", "message": "HEVC/H.265 can stutter on some browsers or hardware.", "fixable": False})

    return {
        "ok": True,
        "issues": issues,
        "video": {
            "codec": codec or None,
            "format": format_name or None,
            "duration": float(duration) if duration else None,
            "bitrate": int(bitrate) if bitrate else None,
            "avg_fps": avg_fps or None,
            "r_fps": r_fps or None,
            "is_mp4": is_mp4,
            "is_faststart": bool(is_faststart_val) if is_mp4 else None,
            "is_fragmented": bool(is_fragmented) if is_mp4 else None,
        },
    }
