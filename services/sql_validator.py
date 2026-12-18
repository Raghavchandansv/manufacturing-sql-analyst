"""Compile candidate SQL against an empty schema. Never run the candidate."""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
TABLES = frozenset("""
    production_lines machines products shifts downtime_reasons defect_types
    production_records downtime_records defect_records
""".split())
FUNCTIONS = frozenset("""
    abs avg cast ceil ceiling coalesce count date datetime dense_rank first_value
    floor group_concat ifnull iif instr julianday lag last_value lead length like
    lower ltrim max min nullif printf rank replace round row_number rtrim
    strftime substr substring sum time total trim typeof unixepoch upper
""".split())


class SQLValidationError(sqlite3.DatabaseError):
    """The statement is invalid or outside the analytics policy."""


def authorize(action, arg1, arg2, database, source):
    """SQLite resolves aliases and nested reads before calling this policy."""
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and arg1 in TABLES and database in (None, "main"):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def validate_sql(sql: str, params=()) -> None:
    """Raise SQLValidationError on rejection. Success does not imply KPI accuracy."""
    if not isinstance(sql, str) or len(sql) > 16000 or "\x00" in sql:
        raise SQLValidationError("Invalid or oversized SQL input.")
    if not re.match(r"\s*(SELECT|WITH)\b", sql, re.I | re.ASCII):
        raise SQLValidationError("Expected SELECT or WITH.")
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.execute("PRAGMA query_only = ON")
        db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 100)
        db.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 20)
        db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 100)
        db.set_authorizer(authorize)
        try:
            # execute() rejects trailing statements. EXPLAIN returns bytecode only.
            db.execute("EXPLAIN " + sql, params).close()
        except (sqlite3.Error, ValueError, OverflowError) as exc:
            raise SQLValidationError("Invalid SQL or disallowed operation.") from exc
