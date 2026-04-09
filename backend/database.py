from sqlmodel import SQLModel, create_engine, Session

sqlite_file_name = "databaseb.db"
sqlite_url = f"sqlite:///{sqlite_file_name}"

connect_args = {"check_same_thread": False}
# Reduce noisy SQL logs; app-level logging will emit important events instead.
engine = create_engine(sqlite_url, echo=False, connect_args=connect_args)

def create_db_and_tables():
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
