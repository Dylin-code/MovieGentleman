"""
Movies router — list / CRUD / import / stream plus the auto-tag and
auto-actress enrichment tasks. Thin HTTP layer that delegates to services.

WP4 T4.1 split: media-processing endpoints live in ``routers/media.py``,
settings in ``routers/settings.py`` and tags in ``routers/tags.py`` — all under
the same ``/movies`` prefix, URLs unchanged. This router owns the catch-all
``/{movie_id}`` routes, so ``main.py`` registers it **after** the literal-path
routers.
"""

import logging
import os
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlmodel import Session, col, select

from backend.database import get_session
from backend.models import Movie, MovieDetailRead, MovieRead
from backend.schemas import ActressUpdate, ImportRequest, RatingUpdate
from backend.services.actress_service import (
    auto_fill_actress_single_task,
    auto_fill_actress_task,
)
from backend.services.auto_tag_service import (
    auto_tag_movies_task,
    auto_tag_single_movie_task,
)
from backend.services.movie_service import MovieService
from backend.services.pipeline import enqueue_import_pipeline
from backend.services.status_manager import StatusManager
from backend.services.streaming_service import stream_file_with_ranges
from backend.services.thumbnail_service import movie_ids_needing_thumbnails
from backend.jobs.models import JobType, Priority
from backend.jobs.queue import enqueue_batch
from backend.jobs.scheduler import notify_scheduler

router = APIRouter(prefix="/movies", tags=["movies"])
logger = logging.getLogger("moviegentleman.movies")


# ===================================================================
# Enrichment task endpoints (must be before /{movie_id})
# ===================================================================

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


# ===================================================================
# Import / backfill / library maintenance (must be before /{movie_id})
# ===================================================================

@router.post("/import")
def import_movies_from_path(
    request: ImportRequest,
    background_tasks: BackgroundTasks,
    generate_thumbnails: bool = True,
    auto_tag: bool = False,
    auto_tag_retry_zero_rating: bool = False,
    auto_process: bool = True,
    faststart: Optional[bool] = None,
    session: Session = Depends(get_session),
):
    """Import a folder of movies.

    ``auto_process`` (default true) runs the playability pipeline on newly
    imported files: each is probed and, per the D7 policy, gets a thumbnail /
    optimize job so it ends up browser-playable with no manual step. The old
    ``faststart`` flag is accepted as a backward-compatible alias — when given
    it overrides ``auto_process``.
    """
    svc = MovieService(session)
    added_count, skipped_count, errors, added_paths = svc.import_movies(request.path)

    if generate_thumbnails:
        thumb_ids = movie_ids_needing_thumbnails(session, force=False)
        if thumb_ids:
            enqueue_batch(
                session, JobType.THUMBNAIL, thumb_ids,
                priority=Priority.IMPORT, payload={"force": False},
            )
            notify_scheduler()
    if auto_tag:
        background_tasks.add_task(auto_tag_movies_task, False, 5, 0.2, 12, auto_tag_retry_zero_rating)

    process_enabled = faststart if faststart is not None else auto_process
    if process_enabled and added_paths:
        try:
            raw_ids = session.exec(select(Movie.id).where(col(Movie.path).in_(added_paths))).all()
            added_ids = [int(x) for x in raw_ids if x is not None]
        except Exception:
            added_ids = []
        if added_ids:
            enqueue_import_pipeline(
                session,
                added_ids,
                priority=Priority.IMPORT,
                generate_thumbnail=generate_thumbnails,
            )
            notify_scheduler()

    return {"added": added_count, "skipped": skipped_count, "errors": errors}


@router.post("/backfill-probe")
def backfill_probe(force: bool = False, session: Session = Depends(get_session)):
    """Enqueue probe jobs (BATCH priority) to backfill ``media_info``.

    Without ``force`` only movies that have never been probed
    (``media_info IS NULL``) are enqueued — this rescues the pre-WP2 library
    (and the movies "stuck" before the pipeline existed). ``force=true``
    re-probes every movie.
    """
    if force:
        raw_ids = session.exec(select(Movie.id)).all()
    else:
        raw_ids = session.exec(select(Movie.id).where(col(Movie.media_info).is_(None))).all()
    movie_ids = [int(x) for x in raw_ids if x is not None]

    jobs = enqueue_import_pipeline(session, movie_ids, priority=Priority.BATCH)
    notify_scheduler()
    batch_id = jobs[0].batch_id if jobs else None
    return {"enqueued": len(jobs), "batch_id": batch_id}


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

@router.get("/{movie_id}", response_model=MovieDetailRead)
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


# --- Per-movie enrichment tasks ---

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


# --- Streaming ---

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
