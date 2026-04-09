import os
import tempfile

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.models import Movie
from backend.services.movie_service import MovieService


def test_get_movie(db_session: Session):
    movie = Movie(filename="a.mp4", path="/tmp/a.mp4", designation="ABC-123")
    db_session.add(movie)
    db_session.commit()
    db_session.refresh(movie)

    svc = MovieService(db_session)
    found = svc.get_movie(movie.id)
    assert found.designation == "ABC-123"


def test_get_movie_not_found(db_session: Session):
    svc = MovieService(db_session)
    with pytest.raises(HTTPException) as exc_info:
        svc.get_movie(9999)
    assert exc_info.value.status_code == 404


def test_update_rating(db_session: Session):
    movie = Movie(filename="b.mp4", path="/tmp/b.mp4", designation="XYZ-456")
    db_session.add(movie)
    db_session.commit()
    db_session.refresh(movie)

    svc = MovieService(db_session)
    updated = svc.update_rating(movie.id, 8)
    assert updated.feel == 8


def test_update_rating_invalid(db_session: Session):
    movie = Movie(filename="c.mp4", path="/tmp/c.mp4", designation="DEF-789")
    db_session.add(movie)
    db_session.commit()
    db_session.refresh(movie)

    svc = MovieService(db_session)
    with pytest.raises(HTTPException) as exc_info:
        svc.update_rating(movie.id, 11)
    assert exc_info.value.status_code == 400


def test_delete_movie(db_session: Session):
    movie = Movie(filename="d.mp4", path="/nonexistent/d.mp4", designation="GHI-012")
    db_session.add(movie)
    db_session.commit()
    db_session.refresh(movie)

    svc = MovieService(db_session)
    result = svc.delete_movie(movie.id, delete_file=False)
    assert result["ok"] is True

    with pytest.raises(HTTPException):
        svc.get_movie(movie.id)


def test_import_movies(db_session: Session):
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create a fake video file
        test_file = os.path.join(tmpdir, "ABC-123.mp4")
        with open(test_file, "wb") as f:
            f.write(b"\x00" * 100)

        svc = MovieService(db_session)
        added, skipped, errors, paths = svc.import_movies(tmpdir)
        assert added == 1
        assert skipped == 0
        assert len(paths) == 1

        # Import again — should skip
        added2, skipped2, errors2, paths2 = svc.import_movies(tmpdir)
        assert added2 == 0
        assert skipped2 == 1


def test_get_movies_search(db_session: Session):
    m1 = Movie(filename="ABC-123.mp4", path="/tmp/ABC-123.mp4", designation="ABC-123")
    m2 = Movie(filename="XYZ-456.mp4", path="/tmp/XYZ-456.mp4", designation="XYZ-456")
    db_session.add(m1)
    db_session.add(m2)
    db_session.commit()

    svc = MovieService(db_session)
    results = svc.get_movies(q="ABC")
    assert len(results) == 1
    assert results[0].designation == "ABC-123"
