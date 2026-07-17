import os

# Keep the background job scheduler dormant under tests — jobs tests drive
# their own JobScheduler instances against isolated in-memory engines, and the
# TestClient startup event must not spin up the production dispatcher thread
# against the real database. Set before importing backend.main (via fixtures).
os.environ.setdefault("MG_ENABLE_SCHEDULER", "0")

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, Session, create_engine
from fastapi.testclient import TestClient

from backend.database import get_session


@pytest.fixture(autouse=True)
def _seed_capabilities():
    """Keep tests hermetic: seed a deterministic capability cache so nothing in
    the suite spawns a real ffmpeg probe. Capability-specific tests reset the
    cache and re-detect with an injected runner. The default seed advertises the
    full NVENC path so the transcode ladder keeps its historical NVENC→x264
    shape for tests that don't care about detection.
    """
    from backend.media import capabilities

    capabilities.reset_capabilities_cache()
    capabilities.set_capabilities(
        capabilities.Capabilities(
            has_nvenc=True, has_nvdec=True, has_scale_cuda=True, detail="test-seed"
        )
    )
    yield
    capabilities.reset_capabilities_cache()


@pytest.fixture()
def db_engine():
    import backend.models  # noqa: F401  — ensure all models are registered
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


@pytest.fixture()
def db_session(db_engine):
    with Session(db_engine) as session:
        yield session


@pytest.fixture()
def client(db_engine):
    from backend.main import app

    def _override():
        with Session(db_engine) as session:
            yield session

    app.dependency_overrides[get_session] = _override
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()
