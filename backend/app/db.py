"""Two engines on one SQLite file.

Writers use BEGIN IMMEDIATE, so a read-then-write transaction waits for the lock
up front and never fails half way with SQLITE_BUSY. Readers use a plain BEGIN and,
thanks to WAL, are not blocked by writers.
"""
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session

from .config import get_settings


class Base(DeclarativeBase):
    pass


def _engine(begin: str):
    s = get_settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.files_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{s.db_path}", connect_args={"timeout": 30, "check_same_thread": False}
    )

    @event.listens_for(engine, "connect")
    def _connect(conn, _):
        conn.isolation_level = None  # we emit BEGIN ourselves
        cur = conn.cursor()
        for pragma in ("journal_mode=WAL", "foreign_keys=ON", "synchronous=NORMAL"):
            cur.execute(f"PRAGMA {pragma}")
        cur.close()

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql(begin)

    return engine


@lru_cache
def write_engine():
    return _engine("BEGIN IMMEDIATE")


@lru_cache
def read_engine():
    return _engine("BEGIN")


@contextmanager
def write_session():
    with Session(write_engine(), expire_on_commit=False) as s:
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise


@contextmanager
def read_session():
    with Session(read_engine(), expire_on_commit=False) as s:
        yield s
