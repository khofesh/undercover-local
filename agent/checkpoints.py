"""The claim graph's saved progress in a SQLite database of its own."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.sqlite import SqliteSaver


def path() -> str:
    """Return the checkpointer path, from UNDERCOVER_CHECKPOINTS or checkpoints.db."""
    return os.getenv("UNDERCOVER_CHECKPOINTS", "checkpoints.db")


def connect() -> sqlite3.Connection:
    """Open the checkpointer's database with WAL and a 30-second lock wait."""
    conn = sqlite3.connect(path(), check_same_thread=False, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def saver(conn: sqlite3.Connection | None = None) -> SqliteSaver:
    """Build the synchronous SQLite checkpointer."""
    checkpointer = SqliteSaver(conn or connect())
    checkpointer.setup()
    return checkpointer


@contextmanager
def opened() -> Iterator[SqliteSaver]:
    """Open a checkpointer on its own connection and close it when the run ends."""
    conn = connect()
    try:
        checkpointer = SqliteSaver(conn)
        checkpointer.setup()
        yield checkpointer
    finally:
        conn.close()
