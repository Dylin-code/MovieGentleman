from datetime import datetime
from typing import Any, Dict, List, Optional
from sqlmodel import Field, Relationship, SQLModel
from sqlalchemy import Column
from sqlalchemy.types import JSON, LargeBinary
from backend.utils.paths import default_ssd_tmp_dir

class MovieTagLink(SQLModel, table=True):
    movie_id: Optional[int] = Field(default=None, foreign_key="movie.id", primary_key=True)
    tag_id: Optional[int] = Field(default=None, foreign_key="tag.id", primary_key=True)

class TagBase(SQLModel):
    name: str = Field(index=True, unique=True)

class Tag(TagBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    movies: List["Movie"] = Relationship(back_populates="tags", link_model=MovieTagLink)

class TagRead(TagBase):
    id: int

class MovieBase(SQLModel):
    designation: str = Field(index=True)
    filename: str
    path: str
    girl_name: Optional[str] = Field(default=None, index=True)
    feel: int = Field(default=0)
    optimized_at: Optional[datetime] = Field(default=None, index=True)
    # WP2 playability pipeline state (T2.1). ``web_ready`` is tri-state:
    # ``None`` == not yet probed, ``True`` == browser-playable, ``False`` ==
    # needs (or is awaiting) processing. ``processing_state`` tracks the
    # pipeline lifecycle: none|queued|processing|ready|failed.
    web_ready: Optional[bool] = Field(default=None, index=True)
    processing_state: str = Field(default="none", index=True)
    last_error: Optional[str] = Field(default=None)

class Movie(MovieBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    # Full probe result (media.probe.MediaInfo as a dict). Kept off the list
    # response (see MovieRead) — only the single-movie detail view exposes it.
    # ``none_as_null`` so an un-probed movie is a genuine SQL NULL (what the
    # backfill query filters on), not the JSON string "null".
    media_info: Optional[Dict[str, Any]] = Field(
        default=None, sa_column=Column(JSON(none_as_null=True))
    )
    tags: List[Tag] = Relationship(back_populates="movies", link_model=MovieTagLink)


class MovieEmbedding(SQLModel, table=True):
    """
    Stores a normalized CLIP embedding for a movie (float32 bytes).
    """
    movie_id: Optional[int] = Field(default=None, foreign_key="movie.id", primary_key=True)
    model_name: str = Field(default="openai/clip-vit-large-patch14", index=True)
    dim: int = Field(default=0)
    vector: bytes = Field(sa_column=Column(LargeBinary, nullable=False))


class MovieFaceEmbedding(SQLModel, table=True):
    """
    Stores a normalized face embedding for a movie (float32 bytes), intended for actress matching.
    This embedding is derived from multiple detected faces across frames and averaged+normalized.
    """
    movie_id: Optional[int] = Field(default=None, foreign_key="movie.id", primary_key=True)
    model_name: str = Field(default="insightface-buffalo_l", index=True)
    dim: int = Field(default=0)
    vector: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    sample_face_count: int = Field(default=0)


class ActressEmbedding(SQLModel, table=True):
    """
    Stores a normalized CLIP embedding prototype for an actress (float32 bytes).
    """
    name: str = Field(primary_key=True, index=True)
    model_name: str = Field(default="openai/clip-vit-large-patch14", index=True)
    dim: int = Field(default=0)
    vector: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    sample_count: int = Field(default=0)


class ActressFaceEmbedding(SQLModel, table=True):
    """
    Stores a normalized face-embedding prototype for an actress (float32 bytes),
    built from movies that have `girl_name` labels.
    """
    name: str = Field(primary_key=True, index=True)
    model_name: str = Field(default="insightface-buffalo_l", index=True)
    dim: int = Field(default=0)
    vector: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    sample_count: int = Field(default=0)

class MovieRead(MovieBase):
    id: int
    tags: List[TagRead] = []


class MovieDetailRead(MovieRead):
    """Single-movie response — adds ``media_info`` (omitted from list views)."""
    media_info: Optional[Dict[str, Any]] = None


class AppConfig(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    optimize_max_workers: int = Field(default=3)
    use_ssd_tmp: bool = Field(default=True)
    ssd_tmp_dir: str = Field(default_factory=default_ssd_tmp_dir)
