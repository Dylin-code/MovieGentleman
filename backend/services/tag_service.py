"""
Tag CRUD and movie-tag linking.
"""

from fastapi import HTTPException
from sqlmodel import Session, select

from backend.models import Movie, MovieTagLink, Tag, TagBase


class TagService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_tags(self):
        return self.session.exec(select(Tag).order_by(Tag.name)).all()

    def create_tag(self, tag: TagBase) -> Tag:
        existing = self.session.exec(select(Tag).where(Tag.name == tag.name)).first()
        if existing:
            raise HTTPException(status_code=400, detail="Tag already exists")
        new_tag = Tag.model_validate(tag)
        self.session.add(new_tag)
        self.session.commit()
        self.session.refresh(new_tag)
        return new_tag

    def delete_tag(self, tag_id: int) -> dict:
        tag = self.session.get(Tag, tag_id)
        if not tag:
            raise HTTPException(status_code=404, detail="Tag not found")
        self.session.delete(tag)
        self.session.commit()
        return {"ok": True}

    def add_tag_to_movie(self, movie_id: int, tag_id: int) -> dict:
        movie = self.session.get(Movie, movie_id)
        tag = self.session.get(Tag, tag_id)
        if not movie or not tag:
            raise HTTPException(status_code=404, detail="Movie or Tag not found")
        link = self.session.exec(
            select(MovieTagLink)
            .where(MovieTagLink.movie_id == movie_id)
            .where(MovieTagLink.tag_id == tag_id)
        ).first()
        if not link:
            link = MovieTagLink(movie_id=movie_id, tag_id=tag_id)
            self.session.add(link)
            self.session.commit()
        return {"ok": True}

    def remove_tag_from_movie(self, movie_id: int, tag_id: int) -> dict:
        link = self.session.exec(
            select(MovieTagLink)
            .where(MovieTagLink.movie_id == movie_id)
            .where(MovieTagLink.tag_id == tag_id)
        ).first()
        if not link:
            raise HTTPException(status_code=404, detail="Tag not assigned to movie")
        self.session.delete(link)
        self.session.commit()
        return {"ok": True}
