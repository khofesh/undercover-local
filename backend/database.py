"""The database connection: SQLite by default, Postgres when DATABASE_URL is set.

Queries are SQL with ? placeholders on both. Statements outside write() commit
on their own; write() runs one transaction, one writer at a time on both.
"""

import os
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any

import sqlalchemy
import sqlalchemy.event
from sqlalchemy.engine import CursorResult
from sqlalchemy.pool import NullPool

WRITE_LOCK = 72_616_365


def url() -> str:
    """Return DATABASE_URL, or the SQLite file in UNDERCOVER_DB, for SQLAlchemy."""
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        return re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", database_url)
    return f"sqlite:///{os.getenv('UNDERCOVER_DB', 'undercover.db')}"


def sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    """Turn on WAL, foreign keys and a 30-second lock wait on SQLite."""
    for pragma in ("busy_timeout = 30000", "foreign_keys = ON", "journal_mode = WAL"):
        dbapi_connection.execute(f"PRAGMA {pragma}")


@cache
def engine(address: str) -> sqlalchemy.Engine:
    """Make one engine per address, with transactions run by write()."""
    if address.startswith("sqlite"):
        created = sqlalchemy.create_engine(
            address,
            poolclass=NullPool,
            isolation_level="AUTOCOMMIT",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        sqlalchemy.event.listen(created, "connect", sqlite_pragmas)
        return created
    return sqlalchemy.create_engine(
        address,
        isolation_level="AUTOCOMMIT",
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,
    )


def now_text(offset_hours: int = 0) -> str:
    """Return the UTC time in the format every stored time uses."""
    moment = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=offset_hours)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


class Row(dict[str, Any]):
    """A result row, read by column name or by position."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class Result:
    """The rows of one statement, and how many rows it changed."""

    def __init__(self, result: CursorResult[Any]) -> None:
        self.result = result
        self.rowcount = result.rowcount

    def fetchone(self) -> Any:
        """Return the next Row, or None."""
        row = self.result.mappings().fetchone()
        return None if row is None else Row(row)

    def fetchall(self) -> list[Row]:
        return [Row(row) for row in self.result.mappings().fetchall()]


class Connection:
    """One connection to SQLite or Postgres, taking SQL with ? placeholders."""

    def __init__(self, connection: sqlalchemy.Connection) -> None:
        self.connection = connection
        self.postgres = connection.dialect.name == "postgresql"

    def statement(self, sql: str) -> str:
        """Use psycopg's placeholders on Postgres."""
        return sql.replace("%", "%%").replace("?", "%s") if self.postgres else sql

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Result:
        if not params:
            return Result(self.connection.exec_driver_sql(sql))
        return Result(
            self.connection.exec_driver_sql(self.statement(sql), tuple(params))
        )

    def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> None:
        if rows:
            self.connection.exec_driver_sql(
                self.statement(sql), [tuple(row) for row in rows]
            )

    @contextmanager
    def write(self) -> Iterator["Connection"]:
        """Run one transaction, holding the write lock so writers go one at a time."""
        if self.postgres:
            self.execute("BEGIN")
            self.execute("SELECT pg_advisory_xact_lock(?)", (WRITE_LOCK,))
        else:
            self.execute("BEGIN IMMEDIATE")
        try:
            yield self
        except BaseException:
            self.execute("ROLLBACK")
            raise
        self.execute("COMMIT")

    def close(self) -> None:
        self.connection.close()


def connect() -> Connection:
    """Open a connection to the database."""
    return Connection(engine(url()).connect())


def connection() -> Iterator[Connection]:
    """Yield a connection for one request and close it at the end."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
