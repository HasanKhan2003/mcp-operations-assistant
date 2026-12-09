"""Database access for the MCP server.

Read tools get a read-only connection (SQLite ``mode=ro``), so a bug in a read
tool cannot change data. Write tools get a separate read-write connection.
A new connection is opened for each call: the SDK runs tool functions in
worker threads, and SQLite connections must not be shared across threads.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from hr_mcp.errors import invalid
from hr_mcp.schema import CURRENT_MARKER


class DatabaseMissing(Exception):
    pass


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise DatabaseMissing(f"Database not found at {self.path}. Build it with: uv run hr-build-db")
        with self.read() as conn:
            meta = dict(conn.execute("SELECT key, value FROM meta"))
            self.dept_names: dict[str, str] = dict(conn.execute("SELECT dept_no, dept_name FROM departments"))
        self.data_end_date: str = meta["data_end_date"]
        self.data_start_date: str = "1985-01-01"

    def _connect(self, uri_mode: str) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.path.as_posix()}?mode={uri_mode}", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect("ro")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Read-write connection inside one transaction. Commits on success, rolls back on any error.

        BEGIN IMMEDIATE takes the write lock before anything is read, so the checks a write tool
        makes cannot be invalidated by another write before it commits.
        """
        conn = self._connect("rw")
        conn.isolation_level = None  # manage the transaction explicitly
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def resolve_date(self, value: date | None, field: str = "as_of") -> str:
        """Default to the data end date and keep dates inside the range the data covers."""
        if value is None:
            return self.data_end_date
        iso = value.isoformat()
        if not (self.data_start_date <= iso <= self.data_end_date):
            raise invalid(
                f"{field} {iso} is outside the data, which covers {self.data_start_date} to {self.data_end_date}."
            )
        return iso


def open_end(to_date: str | None) -> str | None:
    """Turn the source's 'still current' marker into None."""
    return None if to_date in (None, CURRENT_MARKER) else to_date
