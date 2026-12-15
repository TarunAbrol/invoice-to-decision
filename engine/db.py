"""One way to run SQL on either database the app uses.

Locally, in tests and in run_all.py, a workspace is a SQLite file. On the live site the data lives in
Supabase Postgres: each account is a Tenant, and every statement for it runs as that account, so the
database's row-level security decides which rows it sees and changes. The shared tables (AI cache, usage,
evaluations) are used by the server itself: SHARED.

connect(target) yields a connection whose execute(sql, args) takes ? placeholders and returns rows as plain
dicts. Everything inside one `with` block is one transaction: all of it happens, or none of it.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

SCHEMA_NAME = "goodinvoice"   # the Postgres schema the app's tables live in (not exposed through the Data API)


class NotConfigured(RuntimeError):
    """An account's data was asked for, but no Supabase database is configured."""


@dataclass(frozen=True)
class Tenant:
    """One person's view of the Postgres database: their company's rows, as their role allows. name and role
    are what the app shows and checks; the database checks the role again itself (teams.py)."""
    account_id: str
    name: str = ""
    role: str = "admin"


class _Shared:
    """The shared tables, used by the server itself rather than by an account."""

    def __repr__(self) -> str:
        return "SHARED"


SHARED = _Shared()

_dsn: str | None = None
_pool = None
_pool_lock = threading.Lock()


def open_pool(dsn: str):
    """A small pool of connections to this Supabase database (session pooler)."""
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    # prepare_threshold=None: no prepared statements, which a connection pooler may not keep
    return ConnectionPool(dsn, min_size=1, max_size=5, open=True, check=ConnectionPool.check_connection,
                          kwargs={"row_factory": dict_row, "prepare_threshold": None})


def configure_postgres(dsn: str | None, pool=None) -> None:
    """Use this Supabase database (a session-pooler connection string) for accounts and shared tables.
    None switches Postgres off, and the app keeps everything in local SQLite files. pool: an open pool to use
    (the app keeps one per server); without it a pool is opened when first needed."""
    global _dsn, _pool
    with _pool_lock:
        if _pool is not None and _pool is not pool and dsn != _dsn:
            _pool.close()          # another database now: the old connections are not needed
            _pool = None
        if pool is not None:
            _pool = pool
        _dsn = dsn or None


def postgres_configured() -> bool:
    return _dsn is not None


def is_postgres(target) -> bool:
    """True when the target lives in Postgres (an account or the shared tables), not in a SQLite file."""
    return isinstance(target, Tenant) or target is SHARED


def to_pyformat(sql: str) -> str:
    """Rewrite ? placeholders as %s for psycopg, and keep literal % signs literal (%%). A ? or % inside a quoted
    string or name is text, not a placeholder."""
    out, quote = [], None
    for ch in sql:
        if ch == "%":
            out.append("%%")
        elif quote:
            out.append(ch)
            if ch == quote:
                quote = None          # a doubled quote ('it''s') closes and reopens: the result is the same
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
        else:
            out.append("%s" if ch == "?" else ch)
    return "".join(out)


def plain(row: dict) -> dict:
    """A Postgres row with the plain types the engine uses: numbers as float, dates and times as ISO text,
    ids as text (SQLite already returns these)."""
    out = {}
    for key, value in row.items():
        if isinstance(value, Decimal):
            value = float(value)
        elif isinstance(value, datetime):
            value = value.isoformat(timespec="seconds")
        elif isinstance(value, date):
            value = value.isoformat()
        elif isinstance(value, uuid.UUID):
            value = str(value)
        out[key] = value
    return out


class Cursor:
    """The result of one statement: rows as dicts, and how many rows it changed."""

    def __init__(self, cursor, postgres: bool):
        self._cursor, self._postgres = cursor, postgres

    def _row(self, row) -> dict:
        return plain(row) if self._postgres else dict(row)

    def fetchone(self) -> dict | None:
        row = self._cursor.fetchone()
        return None if row is None else self._row(row)

    def fetchall(self) -> list[dict]:
        return [self._row(r) for r in self._cursor.fetchall()]

    def __iter__(self):
        return (self._row(r) for r in self._cursor)

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount


class Conn:
    """An open connection inside one transaction."""

    def __init__(self, raw, postgres: bool):
        self._raw, self.postgres = raw, postgres

    def execute(self, sql: str, args=()) -> Cursor:
        if not self.postgres:
            return Cursor(self._raw.execute(sql, tuple(args)), postgres=False)
        cur = self._raw.cursor()
        if args:
            cur.execute(to_pyformat(sql), tuple(args))
        else:
            cur.execute(sql)              # no parameters: psycopg sends the text as it is
        return Cursor(cur, postgres=True)

    def executemany(self, sql: str, rows) -> None:
        if self.postgres:
            self._raw.cursor().executemany(to_pyformat(sql), [tuple(r) for r in rows])
        else:
            self._raw.executemany(sql, [tuple(r) for r in rows])

    def executescript(self, script: str) -> None:
        """Run several statements at once. SQLite only: the Postgres schema comes from supabase/migrations."""
        if self.postgres:
            raise TypeError("executescript is for SQLite workspaces; Postgres tables come from the migrations")
        self._raw.executescript(script)


@contextmanager
def _sqlite(path: Path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(path, timeout=10)
    raw.row_factory = sqlite3.Row
    try:
        yield Conn(raw, postgres=False)
        raw.commit()
    finally:
        raw.close()                   # without a commit, everything since the last one is rolled back


def _get_pool():
    global _pool
    with _pool_lock:
        if _dsn is None:
            raise NotConfigured("No Supabase database is configured (set SUPABASE_DB_URL in the app's secrets).")
        if _pool is None:
            _pool = open_pool(_dsn)
        return _pool


@contextmanager
def _postgres(account_id: str | None):
    with _get_pool().connection() as raw:      # commits when the block ends, rolls back on an exception
        cur = raw.cursor()
        cur.execute("SELECT set_config('search_path', %s, true)", (f"{SCHEMA_NAME}, public",))
        if account_id:
            # Run as this account for the rest of the transaction: auth.uid() returns its id, and row-level
            # security limits every statement to the rows it may see.
            claims = json.dumps({"sub": account_id, "role": "authenticated"})
            cur.execute("SELECT set_config('request.jwt.claims', %s, true)", (claims,))
            cur.execute("SET LOCAL ROLE authenticated")
        yield Conn(raw, postgres=True)


def connect(target):
    """A connection for a SQLite file (a Path), one account (a Tenant) or the shared tables (SHARED)."""
    if isinstance(target, Tenant):
        return _postgres(target.account_id)
    if target is SHARED:
        return _postgres(None)
    return _sqlite(target)
