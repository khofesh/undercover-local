"""The agent's saved progress: in Postgres when DATABASE_URL is set, else SQLite."""

import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from psycopg.rows import DictRow, dict_row


def path() -> str:
    """Return the SQLite checkpoints path: UNDERCOVER_CHECKPOINTS or checkpoints.db."""
    return os.getenv("UNDERCOVER_CHECKPOINTS", "checkpoints.db")


def postgres(database_url: str) -> psycopg.Connection[DictRow]:
    """Connect as PostgresSaver needs: autocommit, dict rows, no prepared statements."""
    return psycopg.Connection[DictRow].connect(
        database_url, autocommit=True, prepare_threshold=None, row_factory=dict_row
    )


def connect() -> Any:
    """Open a connection for the checkpointer: Postgres, or SQLite with WAL."""
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        return postgres(database_url)
    conn = sqlite3.connect(path(), check_same_thread=False, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


POSTGRES_READY: set[str] = set()
SETUP_LOCK = threading.Lock()


def set_up_postgres(database_url: str) -> None:
    """Create the checkpoint tables once per process, before claims run in parallel."""
    with SETUP_LOCK:
        if database_url in POSTGRES_READY:
            return
        with postgres(database_url) as conn:
            PostgresSaver(conn).setup()
        POSTGRES_READY.add(database_url)


def saver(conn: Any = None) -> SqliteSaver | PostgresSaver:
    """Build the synchronous checkpointer on a connection, with its tables."""
    conn = conn or connect()
    if isinstance(conn, sqlite3.Connection):
        checkpointer = SqliteSaver(conn)
        checkpointer.setup()
        return checkpointer
    set_up_postgres(os.environ["DATABASE_URL"])
    return PostgresSaver(conn)


@contextmanager
def opened() -> Iterator[SqliteSaver | PostgresSaver]:
    """Open a checkpointer on its own connection and close it when the run ends."""
    conn = connect()
    try:
        yield saver(conn)
    finally:
        conn.close()
