import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.models import Movie, Tag, TagBase
from backend.services.tag_service import TagService


def test_create_and_get_tags(db_session: Session):
    svc = TagService(db_session)

    tag = svc.create_tag(TagBase(name="action"))
    assert tag.id is not None
    assert tag.name == "action"

    tags = svc.get_tags()
    assert len(tags) == 1
    assert tags[0].name == "action"


def test_create_duplicate_tag_raises(db_session: Session):
    svc = TagService(db_session)
    svc.create_tag(TagBase(name="drama"))

    with pytest.raises(HTTPException) as exc_info:
        svc.create_tag(TagBase(name="drama"))
    assert exc_info.value.status_code == 400


def test_delete_tag(db_session: Session):
    svc = TagService(db_session)
    tag = svc.create_tag(TagBase(name="comedy"))
    result = svc.delete_tag(tag.id)
    assert result["ok"] is True
    assert svc.get_tags() == []


def test_delete_nonexistent_tag_raises(db_session: Session):
    svc = TagService(db_session)
    with pytest.raises(HTTPException) as exc_info:
        svc.delete_tag(9999)
    assert exc_info.value.status_code == 404


def test_add_and_remove_tag_from_movie(db_session: Session):
    svc = TagService(db_session)
    tag = svc.create_tag(TagBase(name="thriller"))

    movie = Movie(filename="test.mp4", path="/tmp/test.mp4", designation="TEST-001")
    db_session.add(movie)
    db_session.commit()
    db_session.refresh(movie)

    result = svc.add_tag_to_movie(movie.id, tag.id)
    assert result["ok"] is True

    # Adding again should be idempotent
    result2 = svc.add_tag_to_movie(movie.id, tag.id)
    assert result2["ok"] is True

    result3 = svc.remove_tag_from_movie(movie.id, tag.id)
    assert result3["ok"] is True


def test_remove_unassigned_tag_raises(db_session: Session):
    svc = TagService(db_session)
    tag = svc.create_tag(TagBase(name="horror"))

    movie = Movie(filename="test.mp4", path="/tmp/test.mp4", designation="TEST-002")
    db_session.add(movie)
    db_session.commit()
    db_session.refresh(movie)

    with pytest.raises(HTTPException) as exc_info:
        svc.remove_tag_from_movie(movie.id, tag.id)
    assert exc_info.value.status_code == 404
