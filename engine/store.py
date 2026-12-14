"""SQLite storage: master data, the AP ledger, and a full audit trail of every run.

ledger  = invoices already approved or paid. Duplicate checks and PO consumption read from here.
runs    = one row per processed invoice, with the decision.
stages  = one row per stage per run, with timings and details (the audit trail the dashboard shows).
"""
from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from .config import DATA, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS vendors (
  vendor_id TEXT PRIMARY KEY, vendor_name TEXT, gstin TEXT, city TEXT, state_code TEXT,
  bank_account TEXT, ifsc TEXT, approved TEXT, phone_on_file TEXT, payment_terms_days INTEGER);
CREATE TABLE IF NOT EXISTS purchase_orders (
  po_number TEXT PRIMARY KEY, vendor_id TEXT, po_date TEXT, description TEXT,
  amount_ex_tax REAL, status TEXT);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, vendor_id TEXT, invoice_number TEXT, invoice_date TEXT,
  po_number TEXT, subtotal REAL, tax REAL, total REAL, status TEXT, note TEXT, source_run INTEGER);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT, duration_ms INTEGER,
  file_name TEXT, file_hash TEXT, decision TEXT, vendor TEXT, invoice_number TEXT, total REAL,
  po_number TEXT, headline TEXT, result_json TEXT, ai_model TEXT, ai_input_mode TEXT, ai_input_tokens INTEGER,
  ai_output_tokens INTEGER, ai_cost_usd REAL, ai_latency_ms INTEGER);
CREATE TABLE IF NOT EXISTS stages (
  run_id INTEGER, idx INTEGER, name TEXT, status TEXT, started_at TEXT, duration_ms INTEGER,
  summary TEXT, detail_json TEXT);
"""


@contextmanager
def conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def _load_csv(c, table, path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return
    cols = list(rows[0].keys())
    c.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  [tuple(r[k] for k in cols) for r in rows])


def reset():
    """Wipe everything and reload master data + seed ledger from CSV. Use before a demo."""
    with conn() as c:
        for t in ("vendors", "purchase_orders", "ledger", "runs", "stages"):
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.executescript(SCHEMA)
        _load_csv(c, "vendors", DATA / "vendors.csv")
        _load_csv(c, "purchase_orders", DATA / "purchase_orders.csv")
        _load_csv(c, "ledger", DATA / "ledger_seed.csv")


def ensure():
    with conn() as c:
        c.executescript(SCHEMA)
        empty = c.execute("SELECT COUNT(*) FROM vendors").fetchone()[0] == 0
    if empty:
        reset()


def q(sql, args=()):
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def vendors():
    return q("SELECT * FROM vendors")


def purchase_orders():
    return q("""SELECT p.*, COALESCE((SELECT SUM(subtotal) FROM ledger l WHERE l.po_number = p.po_number
                AND l.status IN ('Approved','Paid')), 0) AS invoiced_to_date FROM purchase_orders p""")


def ledger():
    return q("SELECT * FROM ledger ORDER BY id")


def add_to_ledger(row: dict):
    with conn() as c:
        c.execute("""INSERT INTO ledger (vendor_id, invoice_number, invoice_date, po_number, subtotal, tax, total,
                     status, note, source_run) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                  (row["vendor_id"], row["invoice_number"], row["invoice_date"], row["po_number"], row["subtotal"],
                   row["tax"], row["total"], "Approved", row.get("note", ""), row.get("source_run")))


def start_run(file_name, file_hash) -> int:
    with conn() as c:
        cur = c.execute("INSERT INTO runs (started_at, file_name, file_hash) VALUES (?,?,?)",
                        (datetime.now().isoformat(timespec="seconds"), file_name, file_hash))
        return cur.lastrowid


def log_stage(run_id, idx, name, status, started_at, duration_ms, summary, detail):
    with conn() as c:
        c.execute("INSERT INTO stages VALUES (?,?,?,?,?,?,?,?)",
                  (run_id, idx, name, status, started_at, duration_ms, summary, json.dumps(detail, default=str)))


def finish_run(run_id, result: dict, duration_ms: int):
    f = result.get("fields", {})
    ai = result.get("ai") or {}
    with conn() as c:
        c.execute("""UPDATE runs SET finished_at=?, duration_ms=?, decision=?, vendor=?, invoice_number=?, total=?,
                     po_number=?, headline=?, result_json=?, ai_model=?, ai_input_mode=?, ai_input_tokens=?,
                     ai_output_tokens=?, ai_cost_usd=?, ai_latency_ms=? WHERE id=?""",
                  (datetime.now().isoformat(timespec="seconds"), duration_ms, result["decision"],
                   result.get("vendor_name"), f.get("invoice_number"), f.get("total"), result.get("po_matched"),
                   result.get("headline"), json.dumps(result, default=str), ai.get("model_id"), ai.get("input_mode"),
                   ai.get("input_tokens"), ai.get("output_tokens"), ai.get("cost_usd"), ai.get("latency_ms"), run_id))


def runs():
    return q("SELECT id, started_at, file_name, decision, vendor, invoice_number, total, po_number, headline, "
             "duration_ms FROM runs ORDER BY id DESC")


def run_detail(run_id):
    r = q("SELECT * FROM runs WHERE id=?", (run_id,))
    s = q("SELECT * FROM stages WHERE run_id=? ORDER BY idx", (run_id,))
    return (r[0] if r else None), s


def runs_with_hash(file_hash):
    return q("SELECT id, decision, started_at FROM runs WHERE file_hash=? AND decision IS NOT NULL ORDER BY id", (file_hash,))
