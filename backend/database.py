from sqlalchemy import event
from sqlmodel import SQLModel, create_engine, Session

sqlite_file_name = "databaseb.db"
sqlite_url = f"sqlite:///{sqlite_file_name}"

connect_args = {"check_same_thread": False}
# Reduce noisy SQL logs; app-level logging will emit important events instead.
engine = create_engine(sqlite_url, echo=False, connect_args=connect_args)


def _apply_sqlite_pragmas(dbapi_connection, _connection_record):
    """Enable WAL + a busy timeout on every new SQLite connection.

    WAL lets readers and a writer proceed concurrently (needed once the job
    scheduler commits from worker threads); ``busy_timeout`` avoids spurious
    ``database is locked`` errors under contention; ``synchronous=NORMAL`` is
    the recommended durability/throughput trade-off for WAL.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


event.listen(engine, "connect", _apply_sqlite_pragmas)

def create_db_and_tables():
    # Import side-effect: register the Job table on the shared metadata so
    # create_all provisions the persistent job queue.
    import backend.jobs.models  # noqa: F401
    SQLModel.metadata.create_all(engine)
    _ensure_movie_columns()
    _ensure_app_config_row()


def _ensure_movie_columns():
    with engine.begin() as conn:
        try:
            rows = conn.exec_driver_sql("PRAGMA table_info(movie)").fetchall()
        except Exception:
            return
        cols = {row[1] for row in rows}
        if "optimized_at" not in cols:
            conn.exec_driver_sql("ALTER TABLE movie ADD COLUMN optimized_at DATETIME")
        # WP2 playability pipeline columns (T2.1).
        if "media_info" not in cols:
            conn.exec_driver_sql("ALTER TABLE movie ADD COLUMN media_info JSON")
        if "web_ready" not in cols:
            conn.exec_driver_sql("ALTER TABLE movie ADD COLUMN web_ready BOOLEAN")
        if "processing_state" not in cols:
            conn.exec_driver_sql(
                "ALTER TABLE movie ADD COLUMN processing_state VARCHAR DEFAULT 'none'"
            )
        if "last_error" not in cols:
            conn.exec_driver_sql("ALTER TABLE movie ADD COLUMN last_error VARCHAR")

def get_session():
    with Session(engine) as session:
        yield session


def _ensure_app_config_row():
    from backend.models import AppConfig

    with Session(engine) as session:
        existing = session.get(AppConfig, 1)
        if existing:
            return
        config = AppConfig(id=1)
        session.add(config)
        session.commit()
