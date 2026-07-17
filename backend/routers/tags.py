"""
Tags router — tag CRUD and per-movie tag assignment under the historical
``/movies`` prefix (split out of ``routers/movies.py`` in WP4 T4.1; URLs
unchanged).
"""

import logging
from typing import List

from fastapi import APIRouter, Depends
from sqlmodel import Session

from backend.database import get_session
from backend.models import Tag, TagBase, TagRead
from backend.services.tag_service import TagService

router = APIRouter(prefix="/movies", tags=["movies"])
logger = logging.getLogger("moviegentleman.tags")


# --- Tag collection (must be above /{movie_id} — registered before movies router) ---

@router.get("/tags", response_model=List[TagRead])
def read_tags(session: Session = Depends(get_session)):
    return TagService(session).get_tags()


@router.post("/tags", response_model=Tag)
def create_tag(tag: TagBase, session: Session = Depends(get_session)):
    return TagService(session).create_tag(tag)


@router.delete("/tags/{tag_id}")
def delete_tag(tag_id: int, session: Session = Depends(get_session)):
    return TagService(session).delete_tag(tag_id)


# --- Per-movie tags ---

@router.post("/{movie_id}/tags")
def add_tag_to_movie(movie_id: int, tag_id: int, session: Session = Depends(get_session)):
    return TagService(session).add_tag_to_movie(movie_id, tag_id)


@router.delete("/{movie_id}/tags/{tag_id}")
def remove_tag_from_movie(movie_id: int, tag_id: int, session: Session = Depends(get_session)):
    return TagService(session).remove_tag_from_movie(movie_id, tag_id)
