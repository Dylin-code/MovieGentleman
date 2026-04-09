import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from backend.database import create_db_and_tables
from backend.routers import movies, system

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

app = FastAPI(title="MovieGentleman Refactored")

origins = [
    "http://localhost:5173",
    "http://localhost:3000",
    "*"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(movies.router)
app.include_router(system.router)

@app.on_event("startup")
def on_startup():
    create_db_and_tables()

app.mount("/", StaticFiles(directory="backend/static", html=True), name="static")

# @app.get("/")
# def read_root():
#     return {"message": "MovieGentleman Backend API is running"}
