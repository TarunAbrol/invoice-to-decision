"""The connection layer on a real Supabase Postgres. Skipped unless TEST_DATABASE_URL is set (a session-pooler
connection string for a test project), so the normal test run needs no network and no keys."""
import os
import uuid

import pytest

from engine import db

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def postgres():
    pytest.importorskip("psycopg")
    db.configure_postgres(DSN)
    yield
    db.configure_postgres(None)


def test_placeholders_and_rows_work_on_postgres(postgres):
    with db.connect(db.SHARED) as c:
        row = c.execute("SELECT ? AS a, '?' AS b, ? AS pct", (1, "5% off")).fetchone()
    assert row == {"a": 1, "b": "?", "pct": "5% off"}


def test_every_statement_for_an_account_runs_as_that_account(postgres):
    account = str(uuid.uuid4())
    with db.connect(db.Tenant(account)) as c:
        row = c.execute("SELECT auth.uid()::text AS uid, current_user AS role").fetchone()
    assert row == {"uid": account, "role": "authenticated"}


def test_the_account_setting_ends_with_its_transaction(postgres):
    with db.connect(db.Tenant(str(uuid.uuid4()))):
        pass
    with db.connect(db.SHARED) as c:
        assert c.execute("SELECT auth.uid() AS uid").fetchone()["uid"] is None
