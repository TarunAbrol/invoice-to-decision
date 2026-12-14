"""The connection layer: one way to run SQL on a SQLite workspace or on an account in Supabase Postgres."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from engine import db


def test_question_marks_become_psycopg_placeholders_outside_quotes():
    sql = "SELECT * FROM t WHERE a = ? AND b = '?' AND c = \"?\" AND d = ?"
    assert db.to_pyformat(sql) == "SELECT * FROM t WHERE a = %s AND b = '?' AND c = \"?\" AND d = %s"


def test_percent_signs_are_kept_literal_for_psycopg():
    assert db.to_pyformat("SELECT name FROM t WHERE name LIKE '%co%' AND id = ?") == \
        "SELECT name FROM t WHERE name LIKE '%%co%%' AND id = %s"


def test_a_doubled_quote_inside_a_string_keeps_the_string_open():
    assert db.to_pyformat("SELECT 'it''s ?', ?") == "SELECT 'it''s ?', %s"


def test_sqlite_insert_returning_gives_the_new_id(tmp_path):
    with db.connect(tmp_path / "t.db") as c:
        c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)")
        first = c.execute("INSERT INTO t (name) VALUES (?) RETURNING id", ("a",)).fetchone()["id"]
        second = c.execute("INSERT INTO t (name) VALUES (?) RETURNING id", ("b",)).fetchone()["id"]
    assert (first, second) == (1, 2)


def test_rows_come_back_as_plain_dicts(tmp_path):
    with db.connect(tmp_path / "t.db") as c:
        c.execute("CREATE TABLE t (a TEXT, b REAL)")
        c.executemany("INSERT INTO t (a, b) VALUES (?, ?)", [("x", 1.5), ("y", 2.0)])
        rows = c.execute("SELECT a, b FROM t ORDER BY a").fetchall()
    assert rows == [{"a": "x", "b": 1.5}, {"a": "y", "b": 2.0}] and type(rows[0]) is dict


def test_one_block_is_one_transaction(tmp_path):
    path = tmp_path / "t.db"
    with db.connect(path) as c:
        c.execute("CREATE TABLE t (a TEXT)")
    with pytest.raises(RuntimeError):
        with db.connect(path) as c:
            c.execute("INSERT INTO t (a) VALUES (?)", ("lost",))
            raise RuntimeError("something failed half way")
    with db.connect(path) as c:
        assert c.execute("SELECT COUNT(*) AS n FROM t").fetchone()["n"] == 0


def test_an_account_needs_a_configured_database():
    db.configure_postgres(None)
    with pytest.raises(db.NotConfigured, match="Supabase"):
        with db.connect(db.Tenant(str(uuid.uuid4()))):
            pass
    assert not db.postgres_configured()
    assert db.is_postgres(db.Tenant("x")) and db.is_postgres(db.SHARED) and not db.is_postgres(Path("w.db"))


def test_postgres_values_become_the_plain_types_the_engine_uses():
    row = {"amount": Decimal("12.50"), "day": date(2026, 12, 4),
           "at": datetime(2026, 12, 4, 10, 2, 11, 512, tzinfo=timezone.utc), "id": uuid.UUID(int=1),
           "n": None, "s": "x"}
    assert db.plain(row) == {"amount": 12.5, "day": "2026-12-04", "at": "2026-12-04T10:02:11+00:00",
                             "id": "00000000-0000-0000-0000-000000000001", "n": None, "s": "x"}
