"""
Settings router — the app-config endpoints under the historical ``/movies``
prefix (split out of ``routers/movies.py`` in WP4 T4.1; URLs unchanged).
"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from backend.database import get_session
from backend.jobs.scheduler import resize_gpu_pool
from backend.schemas import AppConfigRead, AppConfigUpdate
from backend.services.app_config import get_app_config
from backend.utils.paths import default_ssd_tmp_dir

router = APIRouter(prefix="/movies", tags=["movies"])
logger = logging.getLogger("moviegentleman.settings")


@router.get("/settings", response_model=AppConfigRead)
def get_settings(session: Session = Depends(get_session)):
    config = get_app_config(session)
    return AppConfigRead(
        optimize_max_workers=int(config.optimize_max_workers),
        use_ssd_tmp=bool(config.use_ssd_tmp),
        ssd_tmp_dir=str(config.ssd_tmp_dir or default_ssd_tmp_dir()),
    )


@router.patch("/settings", response_model=AppConfigRead)
def update_settings(payload: AppConfigUpdate, session: Session = Depends(get_session)):
    config = get_app_config(session)
    if payload.optimize_max_workers is not None:
        workers = int(payload.optimize_max_workers)
        if workers < 1 or workers > 8:
            raise HTTPException(status_code=400, detail="optimize_max_workers must be between 1 and 8")
        config.optimize_max_workers = workers
    if payload.use_ssd_tmp is not None:
        config.use_ssd_tmp = bool(payload.use_ssd_tmp)
    if payload.ssd_tmp_dir is not None:
        path = str(payload.ssd_tmp_dir).strip()
        if not path:
            raise HTTPException(status_code=400, detail="ssd_tmp_dir cannot be empty")
        config.ssd_tmp_dir = path

    session.add(config)
    session.commit()
    session.refresh(config)
    resize_gpu_pool(int(config.optimize_max_workers))
    return AppConfigRead(
        optimize_max_workers=int(config.optimize_max_workers),
        use_ssd_tmp=bool(config.use_ssd_tmp),
        ssd_tmp_dir=str(config.ssd_tmp_dir or default_ssd_tmp_dir()),
    )
