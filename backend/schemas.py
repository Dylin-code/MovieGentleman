from typing import Optional
from sqlmodel import SQLModel


class ImportRequest(SQLModel):
    path: str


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
