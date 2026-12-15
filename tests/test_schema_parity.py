"""The Supabase migrations match what the engine uses: every SQLite table and column exists in Postgres, and every
table is protected by row-level security (accounts' own tables with the four policies, an account's own profile row,
the rest server-only)."""
import re
import sqlite3

import pytest

from engine import shared, store
from engine.config import ROOT

MIGRATIONS = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
SQL = re.sub(r"--[^\n]*", "", "\n".join(p.read_text(encoding="utf-8") for p in MIGRATIONS).lower())  # no comments
TENANT_TABLES = ["vendors", "purchase_orders", "po_lines", "ledger", "runs", "stages", "resolutions"]
SERVER_TABLES = ["sessions", "ai_cache", "ai_usage", "ai_failures", "eval_runs"]


def _split_top_level(body: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for ch in body:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    return parts + [current]


def postgres_columns() -> dict[str, set[str]]:
    tables = {}
    for name, body in re.findall(r"create table goodinvoice\.(\w+) \((.*?)\n\);", SQL, re.S):
        words = [p.strip().split()[0] for p in _split_top_level(body) if p.strip()]
        tables[name] = {w for w in words if w not in ("unique", "primary", "constraint", "check", "foreign")}
    # later migrations, in order: added, renamed and dropped columns
    for name, action, column, new in re.findall(r"alter table goodinvoice\.(\w+)\s+(add|drop|rename) column (\w+)"
                                                r"(?: to (\w+))?", SQL):
        if action == "add":
            tables[name].add(column)
        elif action == "drop":
            tables[name].discard(column)
        else:
            tables[name].discard(column)
            tables[name].add(new)
    return tables


def dropped_columns(table: str) -> set[str]:
    return set(re.findall(rf"alter table goodinvoice\.{table}\s+drop column (\w+)", SQL))


def sqlite_columns(schema: str) -> dict[str, set[str]]:
    c = sqlite3.connect(":memory:")
    c.executescript(schema)
    names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {t: {r[1] for r in c.execute(f"PRAGMA table_info({t})")} for t in names}


def test_there_are_migrations():
    assert [p.name.split("_", 1)[1] for p in MIGRATIONS] == ["goodinvoice_schema.sql", "goodinvoice_rls.sql",
                                                             "goodinvoice_inbox.sql", "goodinvoice_ap_email.sql",
                                                             "goodinvoice_us.sql"]


@pytest.mark.parametrize("schema", [store.SCHEMA, shared.SCHEMA], ids=["workspace", "shared"])
def test_every_engine_table_and_column_exists_in_postgres(schema):
    pg = postgres_columns()
    for table, columns in sqlite_columns(schema).items():
        assert table in pg, f"{table} is missing from the migrations"
        assert columns <= pg[table], f"{table} lacks {sorted(columns - pg[table])}"


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_account_tables_have_a_tenant_and_the_four_policies(table):
    assert "tenant_id" in postgres_columns()[table]
    assert f"alter table goodinvoice.{table} enable row level security" in SQL
    for action in ("select", "insert", "update", "delete"):
        assert re.search(rf"create policy {table}_{action} on goodinvoice\.{table}\s+for {action} to authenticated", SQL), \
            f"{table} has no {action} policy"


@pytest.mark.parametrize("table", SERVER_TABLES)
def test_server_tables_have_rls_and_no_policy_for_accounts(table):
    assert f"alter table goodinvoice.{table} enable row level security" in SQL
    assert not re.search(rf"create policy \w+ on goodinvoice\.{table}\b", SQL)


def test_an_account_reads_and_changes_only_its_own_company_profile():
    assert "alter table goodinvoice.accounts enable row level security" in SQL
    policies = re.findall(r"create policy (\w+) on goodinvoice\.accounts\s+for (\w+) to authenticated(.*?);", SQL, re.S)
    assert sorted(action for _, action, _ in policies) == ["select", "update"]          # no insert, no delete
    assert all(body.count("id = (select auth.uid())") == (2 if action == "update" else 1)
               for _, action, body in policies)
    granted = {"select": set(), "update": set()}       # a dropped column takes its grants with it
    for grant in re.findall(r"grant ([^;]*) on goodinvoice\.accounts to authenticated", SQL):
        for privilege, columns in re.findall(r"(select|update) \(([^)]*)\)", grant):
            granted[privilege] |= {c.strip() for c in columns.split(",")} - dropped_columns("accounts")
    # an account reads its email code but never changes it; it reads and changes its company and AP mailbox
    assert granted == {"select": {"id", "company_name", "uses_own_data", "inbox_code", "ap_email"},
                       "update": {"company_name", "uses_own_data", "ap_email"}}


def test_an_account_reads_adds_and_deletes_only_its_own_emails_and_never_changes_one():
    assert "tenant_id" in postgres_columns()["inbox"]
    assert "alter table goodinvoice.inbox enable row level security" in SQL
    policies = re.findall(r"create policy (\w+) on goodinvoice\.inbox\s+for (\w+) to authenticated(.*?);", SQL, re.S)
    assert sorted(action for _, action, _ in policies) == ["delete", "insert", "select"]       # no update
    assert all("tenant_id = (select auth.uid())" in body for _, _, body in policies)
    assert "grant select, insert, delete on goodinvoice.inbox to authenticated" in SQL


def test_accounts_never_see_another_accounts_rows():
    """Each read policy allows only the account's own rows, or the shared demo rows when it uses the demo company."""
    for table in TENANT_TABLES:
        policy = re.search(rf"create policy {table}_select on goodinvoice\.{table}.*?;", SQL, re.S).group(0)
        assert "tenant_id = (select auth.uid())" in policy
        assert "tenant_id is not null" not in policy and "or true" not in policy


def test_the_schema_is_not_exposed_and_the_anonymous_role_gets_nothing():
    assert "grant usage on schema goodinvoice to authenticated" in SQL
    assert not re.search(r"grant [^;]* to [^;]*\banon\b", SQL)
