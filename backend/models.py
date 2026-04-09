from datetime import datetime
from typing import List, Optional
from sqlmodel import Field, Relationship, SQLModel
from sqlalchemy import Column
from sqlalchemy.types import LargeBinary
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

class Movie(MovieBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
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


class AppConfig(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    optimize_max_workers: int = Field(default=3)
    use_ssd_tmp: bool = Field(default=True)
    ssd_tmp_dir: str = Field(default_factory=default_ssd_tmp_dir)
