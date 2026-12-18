from __future__ import annotations

from typing import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str | None = None) -> Engine:
    url = database_url or settings.DATABASE_URL
    if not url.startswith("sqlite"):
        raise ValueError("Only SQLite databases are supported in this simplified logger.")

    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)


def ensure_bus_events_schema(target_engine: Engine) -> None:
    """Create bus_events and safely add newer optional columns on existing SQLite DBs."""
    Base.metadata.create_all(bind=target_engine)
    with target_engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(bus_events)")).fetchall()}
        columns = {
            "snapshot_path": "VARCHAR(255)", "source_type": "VARCHAR(32) NOT NULL DEFAULT 'LIVE'",
            "session_id": "VARCHAR(40)", "is_demo": "BOOLEAN NOT NULL DEFAULT 0",
            "ignored": "BOOLEAN NOT NULL DEFAULT 0", "note": "VARCHAR(500)", "corrected_by": "VARCHAR(64)",
        }
        for name, spec in columns.items():
            if cols and name not in cols:
                conn.execute(text(f"ALTER TABLE bus_events ADD COLUMN {name} {spec}"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_bus_events_session_id ON bus_events(session_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_gate_log ON bus_events(is_demo,ignored,occurred_at)"))


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
