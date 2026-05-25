"""Database bootstrap and helpers."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine

from .. import DB_PATH
from . import models  # noqa: F401 — register tables

_engine = None


def engine(db_path: Path | None = None):
    global _engine
    if _engine is None:
        path = db_path or DB_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            f"sqlite:///{path}",
            connect_args={"check_same_thread": False},
        )
        # WAL for concurrent reader/writer friendliness
        with _engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            conn.exec_driver_sql("PRAGMA synchronous=NORMAL")
        SQLModel.metadata.create_all(_engine)
        # Additive column migrations for existing databases.
        _migrate(_engine)
    return _engine


def _migrate(eng) -> None:
    migrations = [
        "ALTER TABLE run ADD COLUMN rclone_pid INTEGER",
        "ALTER TABLE run ADD COLUMN current_transferred_bytes INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE run ADD COLUMN current_speed_bps REAL",
        "ALTER TABLE run ADD COLUMN current_eta_seconds REAL",
    ]
    with eng.begin() as conn:
        for sql in migrations:
            try:
                conn.exec_driver_sql(sql)
            except Exception:
                pass  # column already exists


def reset_engine_for_tests(db_path: Path):
    """Tests call this to point at a tmp_path DB."""
    global _engine
    _engine = None
    return engine(db_path)


@contextmanager
def session():
    with Session(engine()) as s:
        yield s
