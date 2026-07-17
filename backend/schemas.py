from typing import Any, Dict, List, Optional
from sqlmodel import SQLModel


class ImportRequest(SQLModel):
    path: str


class JobCreate(SQLModel):
    """Body for the generic ``POST /jobs`` enqueue endpoint.

    Exactly one of ``movie_id`` (single job) or ``movie_ids`` (batch) may be
    given; both empty enqueues a movie-less job (reserved for future types).
    """

    type: str
    movie_id: Optional[int] = None
    movie_ids: Optional[List[int]] = None
    priority: Optional[int] = None
    payload: Optional[Dict[str, Any]] = None


class RatingUpdate(SQLModel):
    feel: int


class ActressUpdate(SQLModel):
    girl_name: Optional[str] = None


class AppConfigRead(SQLModel):
    optimize_max_workers: int
    use_ssd_tmp: bool
    ssd_tmp_dir: str


class AppConfigUpdate(SQLModel):
    optimize_max_workers: Optional[int] = None
    use_ssd_tmp: Optional[bool] = None
    ssd_tmp_dir: Optional[str] = None


VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.avi', '.mov', '.wmv', '.flv'}
