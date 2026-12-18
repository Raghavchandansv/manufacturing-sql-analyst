"""Read-only SQLite access for the manufacturing analyst."""

import sqlite3
from time import monotonic
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from pathlib import Path

from .sql_validator import authorize, validate_sql

DATABASE = Path(__file__).resolve().parents[1] / "data" / "manufacturing.db"


class QuerySession:
    """Run multiple queries on the same connection."""

    def __init__(self, db: sqlite3.Connection):
        db.set_authorizer(authorize)
        self._db = db

    def execute_query(self, sql: str, params: Sequence | Mapping = ()) -> dict:
        validate_sql(sql, params)
        with closing(self._db.execute(sql, params)) as cursor:
            if cursor.description is None:
                raise ValueError("Expected a query returning columns")
            return {"columns": [field[0] for field in cursor.description],
                    "rows": [list(row) for row in cursor]}

    def preview(self, sql: str) -> dict:
        """Bound resources for a single generated query on a dedicated session."""
        validate_sql(sql)
        deadline = monotonic() + 5
        db = self._db
        previous = db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        db.set_progress_handler(lambda: int(monotonic() >= deadline), 10000)
        try:
            with closing(db.execute(sql)) as cursor:
                rows = cursor.fetchmany(501)
                return {"columns": [field[0] for field in cursor.description],
                        "rows": [list(row) for row in rows[:500]], "truncated": len(rows) > 500}
        finally:
            db.set_progress_handler(None, 0)
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, previous)


@contextmanager
def connection(path: Path = DATABASE) -> Iterator[QuerySession]:
    """Reuse one read-only connection within a with block, then close it."""
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA query_only = ON")
        yield QuerySession(db)


def execute_query(sql: str, params: Sequence | Mapping = ()) -> dict:
    """Run one statement and return ordered columns and rows. SQLite errors propagate."""
    with connection() as session:
        return session.execute_query(sql, params)
