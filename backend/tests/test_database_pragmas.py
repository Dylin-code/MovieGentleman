"""Tests for the SQLite WAL / busy-timeout connect listener (T0.2)."""

from sqlalchemy import event
from sqlmodel import create_engine

from backend.database import _apply_sqlite_pragmas


def test_connect_listener_enables_wal_and_busy_timeout(tmp_path):
    db_path = tmp_path / "pragmas.db"
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    event.listen(engine, "connect", _apply_sqlite_pragmas)

    with engine.connect() as conn:
        journal_mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
        busy_timeout = conn.exec_driver_sql("PRAGMA busy_timeout").scalar()
        synchronous = conn.exec_driver_sql("PRAGMA synchronous").scalar()

    assert str(journal_mode).lower() == "wal"
    assert int(busy_timeout) == 5000
    # synchronous=NORMAL maps to 1
    assert int(synchronous) == 1

    engine.dispose()


def test_production_engine_has_listener_registered():
    from backend.database import engine

    assert event.contains(engine, "connect", _apply_sqlite_pragmas)
