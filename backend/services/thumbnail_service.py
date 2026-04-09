"""
Thumbnail generation — batch and single-movie.
"""

import logging
import os
from typing import List, Tuple

from sqlmodel import Session, select

from backend.database import engine
from backend.models import Movie
from backend.services.status_manager import StatusManager
from backend.utils.video import generate_thumbnail

logger = logging.getLogger("moviegentleman.thumbnails")


def _movies_to_process(session: Session, force: bool) -> List[Tuple[str, str]]:
    movies = session.exec(select(Movie)).all()
    to_process: List[Tuple[str, str]] = []
    for movie in movies:
        if not movie.path or not os.path.exists(movie.path):
            continue
        thumb_path = os.path.splitext(movie.path)[0] + ".jpg"
        if force or not os.path.exists(thumb_path):
            to_process.append((movie.path, thumb_path))
    return to_process


def generate_thumbnails_task(force: bool = False) -> None:
    sm = StatusManager.get()
    status = sm.generation
    if status.is_running:
        return

    status.start()

    try:
        with Session(engine) as session:
            to_process = _movies_to_process(session, force)
            status.total = len(to_process)
            logger.info("event=thumbnails.batch_start total=%d force=%s", len(to_process), str(bool(force)).lower())

            if not to_process:
                status.details = "No videos require thumbnails"
                logger.info("event=thumbnails.batch_skip reason=none_required")
                return

            had_failure = False
            for idx, (video_path, thumb_path) in enumerate(to_process):
                if status.stop_requested:
                    status.details = "Stopped by user"
                    logger.info("event=thumbnails.batch_stop reason=user_request")
                    break
                status.current = idx + 1
                status.details = f"Processing: {os.path.basename(video_path)}"
                success = generate_thumbnail(video_path, thumb_path)
                if not success:
                    had_failure = True
                    status.details = f"Failed: {os.path.basename(video_path)} (check ffmpeg availability/logs)"

            if status.stop_requested:
                status.details = "Stopped by user"
            else:
                status.details = "Completed" if not had_failure else "Completed with errors"
            logger.info(
                "event=thumbnails.batch_done ok=%s had_failure=%s",
                str((not had_failure)).lower(),
                str(bool(had_failure)).lower(),
            )
    except Exception as e:
        status.details = f"Error: {e}"
        logger.exception("event=thumbnails.batch_error err=%s", str(e))
    finally:
        status.is_running = False


def generate_thumbnail_single_task(movie_id: int, force: bool = False) -> None:
    sm = StatusManager.get()
    sm.thumbnail_items[movie_id] = {
        "is_running": True,
        "ok": False,
        "details": "Starting...",
    }

    try:
        with Session(engine) as session:
            movie = session.get(Movie, movie_id)
            if not movie or not movie.path:
                sm.thumbnail_items[movie_id].update({"details": "Movie not found"})
                logger.info("event=thumbnail.single_skip movie_id=%s reason=not_found", str(movie_id))
                return
            if not os.path.exists(movie.path):
                sm.thumbnail_items[movie_id].update({"details": "Video file not found"})
                logger.info("event=thumbnail.single_skip movie_id=%s reason=file_missing", str(movie_id))
                return

            video_path = movie.path
            thumb_path = os.path.splitext(video_path)[0] + ".jpg"
            if (not force) and os.path.exists(thumb_path):
                sm.thumbnail_items[movie_id].update({"ok": True, "details": "Already exists"})
                logger.info("event=thumbnail.single_skip movie_id=%s reason=already_exists", str(movie_id))
                return

            sm.thumbnail_items[movie_id]["details"] = f"Processing: {os.path.basename(video_path)}"
            logger.info(
                "event=thumbnail.single_start movie_id=%s force=%s file=%s",
                str(movie_id),
                str(bool(force)).lower(),
                os.path.basename(video_path),
            )
            ok = generate_thumbnail(video_path, thumb_path)
            sm.thumbnail_items[movie_id].update(
                {"ok": bool(ok), "details": "Completed" if ok else "Failed (check ffmpeg/logs)"}
            )
            logger.info("event=thumbnail.single_done movie_id=%s ok=%s", str(movie_id), str(bool(ok)).lower())
    except Exception as e:
        sm.thumbnail_items[movie_id].update({"details": f"Error: {e}"})
        logger.exception("event=thumbnail.single_error movie_id=%s err=%s", str(movie_id), str(e))
    finally:
        sm.thumbnail_items[movie_id]["is_running"] = False


def get_thumbnail_path(movie: Movie):
    """Return the path to the movie's thumbnail image, or None."""
    if not movie or not movie.path:
        return None
    base_path = os.path.splitext(movie.path)[0]
    for ext in [".jpg", ".JPG", ".png", ".PNG", ".jpeg", ".JPEG"]:
        img_path = base_path + ext
        if os.path.exists(img_path):
            return img_path
    for ext in [".jpg", ".JPG", ".png", ".PNG"]:
        img_path = movie.path + ext
        if os.path.exists(img_path):
            return img_path
    return None
