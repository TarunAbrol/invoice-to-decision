"""The Supabase migrations match what the engine uses: every SQLite table and column exists in Postgres, and every
table is protected by row-level security (a company's own tables with the four policies, a member's own company
profile, the rest server-only)."""
import re
import sqlite3

import pytest

from engine import shared, store
from engine.config import ROOT

MIGRATIONS = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
SQL = re.sub(r"--[^\n]*", "", "\n".join(p.read_text(encoding="utf-8") for p in MIGRATIONS).lower())  # no comments
TENANT_TABLES = ["vendors", "purchase_orders", "po_lines", "ledger", "runs", "stages", "resolutions"]
SERVER_TABLES = ["sessions", "ai_cache", "ai_usage", "ai_failures", "eval_runs", "members", "invites"]
MY_COMPANY = "tenant_id = (select goodinvoice.my_company())"
# a local workspace keeps its company profile in its one accounts row; in Supabase that is the companies table
LOCAL_STAND_INS = {"accounts": ("companies", {"company_name": "name"})}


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


def policies(table: str) -> dict[str, tuple[str, str]]:
    """The table's policies after every migration has run: name -> (action, rest of the statement)."""
    live = {}
    for verb, name, rest in re.findall(rf"(create|drop) policy (\w+) on goodinvoice\.{table}\b(.*?);", SQL, re.S):
        if verb == "drop":
            live.pop(name, None)
        else:
            live[name] = re.match(r"\s+for (\w+) to authenticated(.*)", rest, re.S).groups()
    return live


def granted(table: str) -> dict[str, set[str]]:
    """Columns the authenticated role may select and update, after grants, revokes and dropped columns."""
    result = {"select": set(), "update": set()}
    for verb, privileges in re.findall(rf"(grant|revoke) ([^;]*?) on goodinvoice\.{table}\s+(?:to|from) authenticated",
                                       SQL):
        for privilege, columns in re.findall(r"(select|update) \(([^)]*)\)", privileges):
            names = {c.strip() for c in columns.split(",")}
            result[privilege] = result[privilege] | names if verb == "grant" else result[privilege] - names
    return {k: v - dropped_columns(table) for k, v in result.items()}


def sqlite_columns(schema: str) -> dict[str, set[str]]:
    c = sqlite3.connect(":memory:")
    c.executescript(schema)
    names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {t: {r[1] for r in c.execute(f"PRAGMA table_info({t})")} for t in names}


def test_there_are_migrations():
    assert [p.name.split("_", 1)[1] for p in MIGRATIONS] == ["goodinvoice_schema.sql", "goodinvoice_rls.sql",
                                                             "goodinvoice_inbox.sql", "goodinvoice_ap_email.sql",
                                                             "goodinvoice_us.sql", "goodinvoice_teams.sql"]


@pytest.mark.parametrize("schema", [store.SCHEMA, shared.SCHEMA], ids=["workspace", "shared"])
def test_every_engine_table_and_column_exists_in_postgres(schema):
    pg = postgres_columns()
    for table, columns in sqlite_columns(schema).items():
        if schema is store.SCHEMA and table in LOCAL_STAND_INS:
            table, renamed = LOCAL_STAND_INS[table]
            columns = {renamed.get(c, c) for c in columns}
        assert table in pg, f"{table} is missing from the migrations"
        assert columns <= pg[table], f"{table} lacks {sorted(columns - pg[table])}"


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_account_tables_have_a_tenant_and_the_four_policies(table):
    assert "tenant_id" in postgres_columns()[table]
    assert f"alter table goodinvoice.{table} enable row level security" in SQL
    live = policies(table)
    for action in ("select", "insert", "update", "delete"):
        assert live.get(f"{table}_{action}", ("",))[0] == action, f"{table} has no {action} policy"
        assert MY_COMPANY in live[f"{table}_{action}"][1], f"{table}_{action} isn't limited to the company"


@pytest.mark.parametrize("table", SERVER_TABLES)
def test_server_tables_have_rls_and_no_policy_for_accounts(table):
    assert f"alter table goodinvoice.{table} enable row level security" in SQL
    assert not re.search(rf"create policy \w+ on goodinvoice\.{table}\b", SQL)


def test_a_member_reads_and_changes_only_their_own_company_profile():
    assert "alter table goodinvoice.companies enable row level security" in SQL
    live = policies("companies")
    assert sorted(action for action, _ in live.values()) == ["select", "update"]          # no insert, no delete
    assert all(body.count("id = (select goodinvoice.my_company())") == (2 if action == "update" else 1)
               for action, body in live.values())
    # a member reads the mailbox code but never changes it (the server names it); who changed the profile is kept
    assert granted("companies") == {
        "select": {"id", "name", "ap_email", "uses_own_data", "inbox_code", "updated_by", "updated_at"},
        "update": {"name", "ap_email", "uses_own_data", "updated_by", "updated_at"}}


def test_accounts_are_the_servers_alone():
    assert "alter table goodinvoice.accounts enable row level security" in SQL
    assert policies("accounts") == {}
    assert granted("accounts") == {"select": set(), "update": set()}


def test_my_company_is_a_locked_down_function():
    body = re.search(r"create function goodinvoice\.my_company\(\).*?\$\$;", SQL, re.S).group(0)
    assert "security definer" in body and "set search_path = ''" in body
    assert "revoke execute on function goodinvoice.my_company() from public" in SQL


def test_an_account_reads_adds_and_deletes_only_its_own_emails_and_never_changes_one():
    assert "tenant_id" in postgres_columns()["inbox"]
    assert "alter table goodinvoice.inbox enable row level security" in SQL
    live = policies("inbox")
    assert sorted(action for action, _ in live.values()) == ["delete", "insert", "select"]     # no update
    assert all(MY_COMPANY in body for _, body in live.values())
    assert "grant select, insert, delete on goodinvoice.inbox to authenticated" in SQL


def test_accounts_never_see_another_accounts_rows():
    """Each read policy allows only the account's own rows, or the shared demo rows when it uses the demo company."""
    for table in TENANT_TABLES:
        policy = policies(table)[f"{table}_select"][1]
        assert MY_COMPANY in policy
        assert "tenant_id is not null" not in policy and "or true" not in policy


def test_the_schema_is_not_exposed_and_the_anonymous_role_gets_nothing():
    assert "grant usage on schema goodinvoice to authenticated" in SQL
    assert not re.search(r"grant [^;]* to [^;]*\banon\b", SQL)
