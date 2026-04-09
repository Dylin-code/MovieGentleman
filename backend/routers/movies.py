"""
Movies router — thin HTTP layer that delegates to services.
"""

import json
import logging
import os
import subprocess
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from sqlmodel import Session, col, select

from backend.database import get_session
from backend.models import (
    Movie,
    MovieRead,
    Tag,
    TagBase,
    TagRead,
)
from backend.schemas import (
    ActressUpdate,
    AppConfigRead,
    AppConfigUpdate,
    ImportRequest,
    RatingUpdate,
)
from backend.services.status_manager import StatusManager
from backend.services.movie_service import MovieService
from backend.services.tag_service import TagService
from backend.services.thumbnail_service import (
    generate_thumbnail_single_task,
    generate_thumbnails_task,
    get_thumbnail_path,
)
from backend.services.auto_tag_service import (
    auto_tag_movies_task,
    auto_tag_single_movie_task,
)
from backend.services.actress_service import (
    auto_fill_actress_single_task,
    auto_fill_actress_task,
)
from backend.services.optimize_service import (
    _enqueue_optimize_movie,
    _get_app_config,
    _get_optimize_pool,
    faststart_batch_task,
    faststart_merge_task,
    faststart_remux_task,
    optimize_batch_task,
)
from backend.services.streaming_service import stream_file_with_ranges
from backend.utils.mp4_atoms import is_probably_faststart_mp4, mp4_top_level_atom_summary
from backend.utils.paths import default_ssd_tmp_dir
from backend.utils.video import _resolve_binary, get_video_duration

router = APIRouter(prefix="/movies", tags=["movies"])
logger = logging.getLogger("moviegentleman.movies")


# ===================================================================
# Status endpoints (must be before /{movie_id})
# ===================================================================

@router.get("/generation-status")
def get_generation_status():
    return StatusManager.get().generation.to_dict()


@router.post("/generate-thumbnails/stop")
def stop_generate_thumbnails():
    StatusManager.get().generation.request_stop()
    return {"ok": True}


@router.get("/auto-actress-status")
def get_auto_actress_status():
    return StatusManager.get().auto_actress.to_dict()


@router.post("/auto-actress/stop")
def stop_auto_actress():
    StatusManager.get().auto_actress.request_stop()
    return {"ok": True}


@router.post("/auto-actress")
def trigger_auto_actress(
    background_tasks: BackgroundTasks,
    threshold: float = 0.28,
    frame_count: int = 12,
    force: bool = False,
    use_web: bool = True,
    use_face: bool = True,
    face_threshold: float = 0.35,
    face_target_faces: int = 20,
    face_max_frames: int = 96,
    face_top_k: int = 3,
):
    sm = StatusManager.get()
    if sm.auto_actress.is_running:
        return {"message": "Task already running"}
    background_tasks.add_task(
        auto_fill_actress_task,
        threshold, frame_count, force, use_web, use_face,
        face_threshold, face_target_faces, face_max_frames, face_top_k,
    )
    return {"message": "Started auto-actress task"}


@router.get("/auto-tag-status")
def get_auto_tag_status():
    return StatusManager.get().auto_tag.to_dict()


@router.post("/auto-tag/stop")
def stop_auto_tag():
    StatusManager.get().auto_tag.request_stop()
    return {"ok": True}


@router.post("/auto-tag")
def trigger_auto_tag_movies(
    background_tasks: BackgroundTasks,
    force: bool = False,
    top_k: int = 5,
    threshold: float = 0.2,
    frame_count: int = 30,
    retry_zero_rating: bool = False,
):
    sm = StatusManager.get()
    if sm.auto_tag.is_running:
        return {"message": "Task already running"}
    background_tasks.add_task(auto_tag_movies_task, force, top_k, threshold, frame_count, retry_zero_rating)
    return {"message": "Started auto-tag task"}


@router.post("/generate-thumbnails")
def trigger_generate_thumbnails(background_tasks: BackgroundTasks, force: bool = False):
    sm = StatusManager.get()
    if sm.generation.is_running:
        return {"message": "Task already running"}
    background_tasks.add_task(generate_thumbnails_task, force)
    return {"message": "Started generation task"}


@router.post("/import")
def import_movies_from_path(
    request: ImportRequest,
    background_tasks: BackgroundTasks,
    generate_thumbnails: bool = True,
    auto_tag: bool = False,
    auto_tag_retry_zero_rating: bool = False,
    faststart: bool = False,
    session: Session = Depends(get_session),
):
    svc = MovieService(session)
    added_count, skipped_count, errors, added_paths = svc.import_movies(request.path)

    if generate_thumbnails:
        background_tasks.add_task(generate_thumbnails_task, False)
    if auto_tag:
        background_tasks.add_task(auto_tag_movies_task, False, 5, 0.2, 12, auto_tag_retry_zero_rating)
    if faststart and added_paths:
        try:
            raw_ids = session.exec(select(Movie.id).where(col(Movie.path).in_(added_paths))).all()
            added_ids = [int(x) for x in raw_ids if x is not None]
        except Exception:
            added_ids = []
        if added_ids:
            background_tasks.add_task(optimize_batch_task, added_ids)

    return {"added": added_count, "skipped": skipped_count, "errors": errors}


# --- Tags (must be above /{movie_id}) ---

@router.get("/tags", response_model=List[TagRead])
def read_tags(session: Session = Depends(get_session)):
    return TagService(session).get_tags()


@router.post("/tags", response_model=Tag)
def create_tag(tag: TagBase, session: Session = Depends(get_session)):
    return TagService(session).create_tag(tag)


@router.delete("/tags/{tag_id}")
def delete_tag(tag_id: int, session: Session = Depends(get_session)):
    return TagService(session).delete_tag(tag_id)


# --- Settings (must be above /{movie_id}) ---

@router.get("/settings", response_model=AppConfigRead)
def get_settings(session: Session = Depends(get_session)):
    config = _get_app_config(session)
    return AppConfigRead(
        optimize_max_workers=int(config.optimize_max_workers),
        use_ssd_tmp=bool(config.use_ssd_tmp),
        ssd_tmp_dir=str(config.ssd_tmp_dir or default_ssd_tmp_dir()),
    )


@router.patch("/settings", response_model=AppConfigRead)
def update_settings(payload: AppConfigUpdate, session: Session = Depends(get_session)):
    config = _get_app_config(session)
    if payload.optimize_max_workers is not None:
        workers = int(payload.optimize_max_workers)
        if workers < 1 or workers > 8:
            raise HTTPException(status_code=400, detail="optimize_max_workers must be between 1 and 8")
        config.optimize_max_workers = workers
    if payload.use_ssd_tmp is not None:
        config.use_ssd_tmp = bool(payload.use_ssd_tmp)
    if payload.ssd_tmp_dir is not None:
        path = str(payload.ssd_tmp_dir).strip()
        if not path:
            raise HTTPException(status_code=400, detail="ssd_tmp_dir cannot be empty")
        config.ssd_tmp_dir = path

    session.add(config)
    session.commit()
    session.refresh(config)
    _get_optimize_pool(session)
    return AppConfigRead(
        optimize_max_workers=int(config.optimize_max_workers),
        use_ssd_tmp=bool(config.use_ssd_tmp),
        ssd_tmp_dir=str(config.ssd_tmp_dir or default_ssd_tmp_dir()),
    )


# --- Optimize batch/status (must be above /{movie_id}) ---

@router.get("/optimize/batch-status")
def get_optimize_batch_status():
    return StatusManager.get().optimize_batch.to_dict()


@router.post("/optimize/batch-stop")
def stop_optimize_batch():
    StatusManager.get().optimize_batch.request_stop()
    return {"ok": True}


@router.post("/optimize/batch")
def optimize_batch(background_tasks: BackgroundTasks):
    sm = StatusManager.get()
    if sm.optimize_batch.is_running:
        return {"ok": True, "message": "Optimize batch already running"}
    background_tasks.add_task(optimize_batch_task, None)
    return {"ok": True, "message": "Optimize batch started"}


# --- Cleanup / normalise (must be above /{movie_id}) ---

@router.post("/cleanup-duplicates")
def cleanup_duplicate_imports(dry_run: bool = Query(False), session: Session = Depends(get_session)):
    return MovieService(session).cleanup_duplicates(dry_run)


@router.post("/normalize-filenames")
def normalize_movie_filenames(
    dry_run: bool = Query(False),
    tag_name: Optional[str] = Query(None),
    session: Session = Depends(get_session),
):
    return MovieService(session).normalize_filenames(dry_run, tag_name)


@router.post("/normalize-undo-suffix")
def normalize_undo_suffix(session: Session = Depends(get_session)):
    return MovieService(session).normalize_undo_suffix()


# --- Faststart batch/status (must be above /{movie_id}) ---

@router.get("/faststart/batch-status")
def get_faststart_batch_status():
    return StatusManager.get().faststart_batch.to_dict()


@router.post("/faststart/batch")
def trigger_faststart_batch(background_tasks: BackgroundTasks, overwrite: bool = True):
    sm = StatusManager.get()
    if sm.faststart_batch.is_running:
        return {"message": "Task already running"}
    background_tasks.add_task(faststart_batch_task, None, overwrite)
    return {"message": "Started faststart batch"}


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


# --- Movie list ---

@router.get("", response_model=List[MovieRead])
def read_movies(
    offset: int = 0,
    limit: int = 50,
    q: Optional[str] = None,
    sort_by: str = "newest",
    tags: Optional[List[str]] = Query(None),
    session: Session = Depends(get_session),
):
    return MovieService(session).get_movies(offset, limit, q, sort_by, tags)


# ===================================================================
# /{movie_id} routes (MUST be after all literal-prefix routes)
# ===================================================================

@router.get("/{movie_id}", response_model=MovieRead)
def read_movie(movie_id: int, session: Session = Depends(get_session)):
    return MovieService(session).get_movie(movie_id)


@router.patch("/{movie_id}/rating", response_model=MovieRead)
def update_movie_rating(movie_id: int, payload: RatingUpdate, session: Session = Depends(get_session)):
    return MovieService(session).update_rating(movie_id, payload.feel)


@router.patch("/{movie_id}/actress", response_model=MovieRead)
def update_movie_actress(movie_id: int, payload: ActressUpdate, session: Session = Depends(get_session)):
    return MovieService(session).update_actress(movie_id, payload.girl_name)


@router.delete("/{movie_id}")
def delete_movie(movie_id: int, delete_file: bool = Query(True), session: Session = Depends(get_session)):
    return MovieService(session).delete_movie(movie_id, delete_file)


# --- Per-movie status endpoints ---

@router.get("/{movie_id}/auto-actress-status")
def get_auto_actress_single_status(movie_id: int):
    return StatusManager.get().auto_actress_items.get(
        movie_id, {"is_running": False, "ok": False, "details": "Idle", "chosen": ""},
    )


@router.post("/{movie_id}/auto-actress")
def trigger_auto_actress_single(
    movie_id: int,
    background_tasks: BackgroundTasks,
    threshold: float = 0.28,
    frame_count: int = 12,
    force: bool = True,
    use_web: bool = True,
    use_face: bool = True,
    face_threshold: float = 0.35,
    face_target_faces: int = 20,
    face_max_frames: int = 96,
    face_top_k: int = 3,
):
    sm = StatusManager.get()
    status = sm.auto_actress_items.get(movie_id)
    if status and status.get("is_running"):
        return {"message": "Task already running"}
    background_tasks.add_task(
        auto_fill_actress_single_task,
        movie_id, threshold, frame_count, force, use_web, use_face,
        face_threshold, face_target_faces, face_max_frames, face_top_k,
    )
    return {"message": "Started auto-actress task"}


@router.get("/{movie_id}/thumbnail-generation-status")
def get_thumbnail_generation_status(movie_id: int):
    return StatusManager.get().thumbnail_items.get(movie_id, {"is_running": False, "ok": False, "details": "Idle"})


@router.post("/{movie_id}/generate-thumbnail")
def trigger_generate_thumbnail_single(movie_id: int, background_tasks: BackgroundTasks, force: bool = False):
    sm = StatusManager.get()
    status = sm.thumbnail_items.get(movie_id)
    if status and status.get("is_running"):
        return {"message": "Task already running"}
    background_tasks.add_task(generate_thumbnail_single_task, movie_id, force)
    return {"message": "Started thumbnail generation"}


@router.get("/{movie_id}/auto-tag-status")
def get_auto_tag_single_status(movie_id: int):
    return StatusManager.get().auto_tag_items.get(
        movie_id, {"is_running": False, "ok": False, "details": "Idle", "tags_added": 0},
    )


@router.post("/{movie_id}/auto-tag")
def trigger_auto_tag_single(
    movie_id: int,
    background_tasks: BackgroundTasks,
    top_k: int = 5,
    threshold: float = 0.2,
    frame_count: int = 30,
    retry_zero_rating: bool = False,
):
    sm = StatusManager.get()
    status = sm.auto_tag_items.get(movie_id)
    if status and status.get("is_running"):
        return {"message": "Task already running"}
    background_tasks.add_task(auto_tag_single_movie_task, movie_id, top_k, threshold, frame_count, retry_zero_rating)
    return {"message": "Started auto-tag task"}


@router.get("/{movie_id}/optimize-status")
def get_optimize_status(movie_id: int):
    return StatusManager.get().optimize_items.get(
        movie_id, {"is_running": False, "ok": False, "details": "Idle", "action": None},
    )


@router.post("/{movie_id}/optimize")
def optimize_movie(movie_id: int, background_tasks: BackgroundTasks):
    sm = StatusManager.get()
    status = sm.optimize_items.get(movie_id)
    if status and status.get("is_running"):
        return {"ok": True, "message": "Optimize already running"}
    sm.optimize_items[movie_id] = {
        "is_running": True, "ok": False, "details": "Queued...",
        "action": None, "output_path": "", "overwritten": False,
    }
    background_tasks.add_task(_enqueue_optimize_movie, movie_id)
    return {"ok": True, "message": "Optimize queued"}


@router.get("/{movie_id}/faststart-status")
def get_faststart_status(movie_id: int):
    return StatusManager.get().faststart_items.get(
        movie_id, {"is_running": False, "ok": False, "details": "Idle", "output_path": ""},
    )


@router.post("/{movie_id}/faststart")
def trigger_faststart_remux(movie_id: int, background_tasks: BackgroundTasks, overwrite: bool = True):
    sm = StatusManager.get()
    status = sm.faststart_items.get(movie_id)
    if status and status.get("is_running"):
        return {"message": "Task already running"}
    background_tasks.add_task(faststart_remux_task, movie_id, overwrite)
    return {"message": "Started faststart remux"}


@router.get("/{movie_id}/thumbnail")
def get_thumbnail(movie_id: int, session: Session = Depends(get_session)):
    movie = session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    path = get_thumbnail_path(movie)
    if not path:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(path)


@router.get("/{movie_id}/stream")
def stream_video(movie_id: int, request: Request, session: Session = Depends(get_session)):
    movie = session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    if not movie.path or not os.path.exists(movie.path):
        raise HTTPException(status_code=404, detail=f"Video file not found at {movie.path}")
    return stream_file_with_ranges(movie.path, request)


@router.get("/{movie_id}/stream-faststart")
def stream_faststart_video(movie_id: int, request: Request, session: Session = Depends(get_session)):
    movie = session.get(Movie, movie_id)
    if not movie or not movie.path:
        raise HTTPException(status_code=404, detail="Movie not found")
    base, _ = os.path.splitext(movie.path)
    out_path = base + ".faststart.mp4"
    if not os.path.exists(out_path):
        raise HTTPException(status_code=404, detail="Faststart file not found")
    return stream_file_with_ranges(out_path, request)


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


@router.get("/{movie_id}/preview")
def get_preview_thumbnail(
    movie_id: int,
    t: float = Query(0.0, ge=0.0),
    w: int = Query(160, ge=64, le=512),
    session: Session = Depends(get_session),
):
    movie = session.get(Movie, movie_id)
    if not movie or not movie.path:
        raise HTTPException(status_code=404, detail="Movie not found")
    path = movie.path
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Video file not found")

    duration = get_video_duration(path)
    if duration <= 0:
        raise HTTPException(status_code=400, detail="Video duration unavailable")

    ts = max(0.0, min(float(t), max(0.0, duration - 0.05)))

    try:
        ffmpeg_bin = _resolve_binary("FFMPEG_BIN", "ffmpeg")
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail="ffmpeg not available")

    cmd = [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-ss", f"{ts:.3f}", "-i", path,
        "-frames:v", "1", "-vf", f"scale={int(w)}:-1",
        "-q:v", "8", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0 or not result.stdout:
        raise HTTPException(status_code=500, detail="Preview generation failed")

    return Response(content=result.stdout, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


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
        ffprobe_bin = _resolve_binary("FFPROBE_BIN", "ffprobe")
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail="ffprobe not available")

    cmd = [
        ffprobe_bin, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,profile,pix_fmt,r_frame_rate,avg_frame_rate,bit_rate",
        "-show_entries", "format=duration,bit_rate,format_name", "-of", "json", path,
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise HTTPException(status_code=500, detail="ffprobe failed")

    payload = json.loads(result.stdout.decode("utf-8") or "{}")
    stream = (payload.get("streams") or [{}])[0]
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


# --- Per-movie tags ---

@router.post("/{movie_id}/tags")
def add_tag_to_movie(movie_id: int, tag_id: int, session: Session = Depends(get_session)):
    return TagService(session).add_tag_to_movie(movie_id, tag_id)


@router.delete("/{movie_id}/tags/{tag_id}")
def remove_tag_from_movie(movie_id: int, tag_id: int, session: Session = Depends(get_session)):
    return TagService(session).remove_tag_from_movie(movie_id, tag_id)
