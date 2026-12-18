"""Storage: master data, the AP ledger, and a full audit trail of every run.

ledger  = invoices already approved or paid. Duplicate checks and PO consumption read from here.
runs    = one row per processed invoice, with the decision and its place in the work queue.
stages  = one row per stage per run, with timings and details (the audit trail the dashboard shows).
resolutions = what a person decided about a queued run, and why. Nothing is ever deleted.
accounts = the company the invoices are billed to (engine/company_data.py) and the code of the workspace's
           email address (engine/inbox.py); a local file has one row.
inbox   = PDFs that arrived by email, one row per PDF (engine/inbox.py). Kept as received, never changed.

Every function takes the workspace first: a SQLite file when the app runs locally (see workspace.py), or an
account in Supabase (db.Tenant), so one person's runs never change what the next person sees. SQL goes through
db.py, which runs it on either.
"""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

from . import db as database
from . import teams
from .config import DATA

SCHEMA = """
CREATE TABLE IF NOT EXISTS vendors (
  vendor_id TEXT PRIMARY KEY, vendor_name TEXT, tax_id TEXT, city TEXT, state TEXT,
  bank_account TEXT, routing_number TEXT, approved TEXT, phone_on_file TEXT, payment_terms_days INTEGER, category TEXT);
CREATE TABLE IF NOT EXISTS purchase_orders (
  po_number TEXT PRIMARY KEY, vendor_id TEXT, po_date TEXT, description TEXT,
  amount_ex_tax REAL, status TEXT);
CREATE TABLE IF NOT EXISTS po_lines (
  po_number TEXT, line_no INTEGER, item TEXT, quantity INTEGER, unit_price REAL, amount REAL,
  PRIMARY KEY (po_number, line_no));
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, vendor_id TEXT, invoice_number TEXT, invoice_date TEXT,
  po_number TEXT, subtotal REAL, tax REAL, total REAL, status TEXT, note TEXT, source_run INTEGER);
CREATE INDEX IF NOT EXISTS ledger_by_po ON ledger (po_number);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT, duration_ms INTEGER,
  file_name TEXT, file_hash TEXT, decision TEXT, vendor TEXT, invoice_number TEXT, total REAL,
  po_number TEXT, headline TEXT, result_json TEXT, ai_model TEXT, ai_input_mode TEXT, ai_input_tokens INTEGER,
  ai_output_tokens INTEGER, ai_cost_usd REAL, ai_latency_ms INTEGER, queue_status TEXT DEFAULT 'none',
  actor_name TEXT);
CREATE TABLE IF NOT EXISTS stages (
  run_id INTEGER, idx INTEGER, name TEXT, status TEXT, started_at TEXT, duration_ms INTEGER,
  summary TEXT, detail_json TEXT);
CREATE TABLE IF NOT EXISTS resolutions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, action TEXT, reason TEXT, amount REAL, created_at TEXT,
  actor_name TEXT);
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY CHECK (id = 1), company_name TEXT,
  uses_own_data INTEGER NOT NULL DEFAULT 0, inbox_code TEXT, ap_email TEXT NOT NULL DEFAULT '',
  updated_by TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS inbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL, part_no INTEGER NOT NULL, received_at TEXT,
  sender TEXT, subject TEXT, body TEXT, file_name TEXT, pdf BLOB, file_hash TEXT, note TEXT, po_refs TEXT,
  UNIQUE (message_id, part_no));
"""

# Ledger statuses that use up a PO's value.
BILLED_STATUSES = ("Approved", "Approved (partial)", "Paid")
# Decisions that put a run in the work queue (a REJECT stays until its vendor email is marked sent).
QUEUED_DECISIONS = ("REVIEW", "HOLD", "REJECT")
# Columns added after the first release, so workspaces created earlier are upgraded in place.
ADDED_COLUMNS = {"runs": {"queue_status": "TEXT DEFAULT 'none'", "actor_name": "TEXT"},
                 "resolutions": {"actor_name": "TEXT"},
                 "accounts": {"inbox_code": "TEXT", "ap_email": "TEXT NOT NULL DEFAULT ''", "updated_by": "TEXT",
                              "updated_at": "TEXT"}}


def conn(db):
    """One transaction on a workspace: a SQLite file or a Supabase account."""
    return database.connect(db)




def _load_csv(c, table, path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return
    cols = list(rows[0].keys())
    c.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  [tuple(r[k] for k in cols) for r in rows])


def reset(db: Path):
    """Start the workspace again: delete its runs (with their stages and resolutions) and the ledger rows its
    approvals added. Master data stays, so a company's own imported suppliers and POs survive a reset. A local
    file on the demo company is wiped and reloaded from CSV instead (also how a new file is made)."""
    teams.require_admin(db, "reset the workspace")
    if database.is_postgres(db):
        with conn(db) as c:
            c.execute("DELETE FROM ledger WHERE tenant_id = goodinvoice.my_company() AND source_run IS NOT NULL")
            c.execute("DELETE FROM runs WHERE tenant_id = goodinvoice.my_company()")
        return
    with conn(db) as c:
        c.executescript(SCHEMA)
        own = c.execute("SELECT uses_own_data FROM accounts WHERE id = 1").fetchone()
        if own and own["uses_own_data"]:
            for t in ("resolutions", "stages", "runs"):
                c.execute(f"DELETE FROM {t}")
            c.execute("DELETE FROM ledger WHERE source_run IS NOT NULL")
            return
        for t in ("vendors", "purchase_orders", "po_lines", "ledger", "runs", "stages", "resolutions"):
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.executescript(SCHEMA)
        _load_csv(c, "vendors", DATA / "vendors.csv")
        _load_csv(c, "purchase_orders", DATA / "purchase_orders.csv")
        _load_csv(c, "po_lines", DATA / "po_lines.csv")
        _load_csv(c, "ledger", DATA / "ledger_seed.csv")


def _upgrade(c) -> None:
    """Add columns introduced since a workspace was created (CREATE TABLE IF NOT EXISTS won't)."""
    for table, columns in ADDED_COLUMNS.items():
        have = {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}
        for column, kind in columns.items():
            if column not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _retire_india(c) -> None:
    """A file made before the US demo company has Indian supplier columns (GSTIN, IFSC): start it again."""
    if "gstin" in {row["name"] for row in c.execute("PRAGMA table_info(vendors)")}:
        for t in ("vendors", "purchase_orders", "po_lines", "ledger", "runs", "stages", "resolutions"):
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.execute("UPDATE accounts SET uses_own_data = 0")


def ensure(db: Path):
    """Make a workspace ready to use. A Supabase account needs nothing: its tables come from the migrations and
    the demo company is loaded when the app starts (pg_seed)."""
    if database.is_postgres(db):
        return
    with conn(db) as c:
        _retire_india(c)
        c.executescript(SCHEMA)
        _upgrade(c)
        empty = c.execute("SELECT COUNT(*) AS n FROM vendors").fetchone()["n"] == 0
    if empty:
        reset(db)


def q(db, sql, args=()):
    with conn(db) as c:
        return c.execute(sql, args).fetchall()


VENDOR_COLUMNS = ("vendor_id, vendor_name, tax_id, city, state, bank_account, routing_number, approved, "
                  "phone_on_file, payment_terms_days, category")
LEDGER_COLUMNS = "id, vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total, status, note, source_run"


def vendors(db: Path):
    return q(db, f"SELECT {VENDOR_COLUMNS} FROM vendors ORDER BY vendor_id")


def purchase_orders(db: Path):
    billed = ",".join(f"'{s}'" for s in BILLED_STATUSES)
    return q(db, f"""SELECT p.po_number, p.vendor_id, p.po_date, p.description, p.amount_ex_tax, p.status,
                COALESCE((SELECT SUM(subtotal) FROM ledger l WHERE l.po_number = p.po_number
                AND l.status IN ({billed})), 0) AS invoiced_to_date FROM purchase_orders p ORDER BY p.po_number""")


def po_lines(db: Path, po_number: str):
    """The ordered lines of one purchase order, in line order."""
    return q(db, "SELECT line_no, item, quantity, unit_price, amount FROM po_lines WHERE po_number=? ORDER BY line_no",
             (po_number,))


def ledger(db: Path):
    return q(db, f"SELECT {LEDGER_COLUMNS} FROM ledger ORDER BY id")


def insert_ledger_row(c, row: dict, status: str = "Approved"):
    """Add a ledger row on an open connection (so it can share a transaction with other changes)."""
    c.execute("""INSERT INTO ledger (vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total,
                 status, note, source_run) VALUES (?,?,?,?,?,?,?,?,?,?)""",
              (row["vendor_id"], row["invoice_number"], row["invoice_date"], row["po_number"], row["subtotal"],
               row["tax"], row["total"], status, row.get("note", ""), row.get("source_run")))


def add_to_ledger(db: Path, row: dict):
    with conn(db) as c:
        insert_ledger_row(c, row)


def start_run(db: Path, file_name, file_hash) -> int:
    with conn(db) as c:
        # who processed it: the audit trail names the person, not just the company
        row = c.execute("INSERT INTO runs (started_at, file_name, file_hash, actor_name) VALUES (?,?,?,?) RETURNING id",
                        (datetime.now().isoformat(timespec="seconds"), file_name, file_hash, teams.who(db))).fetchone()
        return row["id"]


def log_stage(db: Path, run_id, idx, name, status, started_at, duration_ms, summary, detail):
    with conn(db) as c:
        c.execute("INSERT INTO stages (run_id, idx, name, status, started_at, duration_ms, summary, detail_json) "
                  "VALUES (?,?,?,?,?,?,?,?)",
                  (run_id, idx, name, status, started_at, duration_ms, summary, json.dumps(detail, default=str)))


def finish_run(db: Path, run_id, result: dict, duration_ms: int):
    f = result.get("fields", {})
    ai = result.get("ai") or {}
    queue_status = "open" if result["decision"] in QUEUED_DECISIONS else "none"
    with conn(db) as c:
        c.execute("""UPDATE runs SET finished_at=?, duration_ms=?, decision=?, vendor=?, invoice_number=?, total=?,
                     po_number=?, headline=?, result_json=?, ai_model=?, ai_input_mode=?, ai_input_tokens=?,
                     ai_output_tokens=?, ai_cost_usd=?, ai_latency_ms=?, queue_status=? WHERE id=?""",
                  (datetime.now().isoformat(timespec="seconds"), duration_ms, result["decision"],
                   result.get("vendor_name"), f.get("invoice_number"), f.get("total"), result.get("po_matched"),
                   result.get("headline"), json.dumps(result, default=str), ai.get("model_id"), ai.get("input_mode"),
                   ai.get("input_tokens"), ai.get("output_tokens"), ai.get("cost_usd"), ai.get("latency_ms"),
                   queue_status, run_id))


def runs(db: Path):
    return q(db, "SELECT id, started_at, file_name, decision, vendor, invoice_number, total, po_number, headline, "
             "duration_ms, queue_status, actor_name FROM runs ORDER BY id DESC")


def run_detail(db: Path, run_id):
    r = q(db, "SELECT * FROM runs WHERE id=?", (run_id,))
    s = q(db, "SELECT * FROM stages WHERE run_id=? ORDER BY idx", (run_id,))
    return (r[0] if r else None), s


def runs_with_hash(db: Path, file_hash):
    return q(db, "SELECT id, decision, started_at FROM runs WHERE file_hash=? AND decision IS NOT NULL ORDER BY id", (file_hash,))


def latest_result(db: Path, file_hash: str) -> dict | None:
    """The full result of the latest finished run of this file, or None when it was never processed here."""
    rows = q(db, "SELECT result_json FROM runs WHERE file_hash=? AND result_json IS NOT NULL ORDER BY id DESC LIMIT 1",
             (file_hash,))
    return json.loads(rows[0]["result_json"]) if rows else None


def decisions_by_hash(db: Path) -> dict[str, str]:
    """The decision of the latest finished run of each file, by file hash."""
    rows = q(db, "SELECT file_hash, decision FROM runs WHERE decision IS NOT NULL ORDER BY id")
    return {r["file_hash"]: r["decision"] for r in rows}


def resolutions(db: Path, run_id: int | None = None):
    """What people decided about queued runs (all of them, or one run's), oldest first."""
    if run_id is None:
        return q(db, "SELECT * FROM resolutions ORDER BY id")
    return q(db, "SELECT * FROM resolutions WHERE run_id=? ORDER BY id", (run_id,))
