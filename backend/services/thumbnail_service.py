"""
Thumbnail helpers — job-queue selection and thumbnail path lookup.

The old synchronous ``generate_thumbnails_task`` / ``generate_thumbnail_single_task``
StatusManager tasks were deleted in T4.3: thumbnail generation runs as jobs on
the persistent queue (:mod:`backend.jobs.handlers`), and the status endpoints
read the job table via :mod:`backend.jobs.compat`.
"""

import logging
import os
from typing import List

from sqlmodel import Session, select

from backend.models import Movie

logger = logging.getLogger("moviegentleman.thumbnails")


def movie_ids_needing_thumbnails(session: Session, force: bool = False) -> List[int]:
    """IDs of movies whose file exists and (with ``force``) lacks a thumbnail.

    Mirrors the old batch task's selection so job-queue enqueues keep the same
    totals the legacy ``generation-status`` progress reported.
    """
    movies = session.exec(select(Movie)).all()
    ids: List[int] = []
    for movie in movies:
        if movie.id is None or not movie.path or not os.path.exists(movie.path):
            continue
        thumb_path = os.path.splitext(movie.path)[0] + ".jpg"
        if force or not os.path.exists(thumb_path):
            ids.append(movie.id)
    return ids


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
