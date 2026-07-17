import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.database import create_db_and_tables
from backend.routers import jobs, media, movies, settings, system, tags

logger = logging.getLogger("moviegentleman.main")


def _scheduler_enabled() -> bool:
    """Whether to run the background job scheduler (disabled under tests)."""
    return os.environ.get("MG_ENABLE_SCHEDULER", "1") == "1"


def _setup_logging():
    """
    Keep logs focused:
    - Disable uvicorn access logs (per-request lines)
    - Silence SQLAlchemy engine debug chatter
    - Provide consistent formatting for feature logs
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    # Silence request access logs.
    access = logging.getLogger("uvicorn.access")
    access.disabled = True
    access.propagate = False

    # Silence verbose SQL engine logs (the engine echo is disabled too).
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.pool").setLevel(logging.WARNING)


_setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup/shutdown lifecycle (T4.4 — replaces the deprecated on_event hooks)."""
    create_db_and_tables()
    if _scheduler_enabled():
        from backend.jobs.scheduler import get_scheduler

        get_scheduler().start()
        logger.info("event=scheduler.launched")
    yield
    if _scheduler_enabled():
        from backend.jobs.scheduler import get_scheduler

        get_scheduler().stop()


app = FastAPI(title="MovieGentleman Refactored", lifespan=lifespan)

# Local single-user tool: the UI is served same-origin from this app's static
# mount, so CORS only matters for dev servers. Explicit localhost whitelist —
# the old ``"*"`` entry combined with ``allow_credentials=True`` was an invalid
# CORS pairing anyway, and nothing in the app uses cookies (T4.4).
origins = [
    "http://localhost:5173",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:3000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# /movies is served by four routers (T4.1). The literal-path routers (settings,
# tags, media) MUST be registered before the movies router, which owns the
# catch-all ``/movies/{movie_id}`` routes.
app.include_router(settings.router)
app.include_router(tags.router)
app.include_router(media.router)
app.include_router(movies.router)
app.include_router(jobs.router)
app.include_router(system.router)

app.mount("/", StaticFiles(directory="backend/static", html=True), name="static")
