"""The shared tables: what is global across visitors. In Supabase when it is configured, else data/shared.db.

ai_cache    = AI reads, keyed by (file hash, model id), so the same invoice is never paid for twice.
ai_usage    = fresh AI reads per day, for the daily limit that protects the owner's keys.
ai_failures = quota errors per model per day; a model with 3 is hidden for the rest of the day.
eval_runs   = accuracy evaluations, one row per reader per run.
accounts    = who can sign in (guest or email), and sessions = their sign-in cookies, stored hashed (accounts.py).
companies   = who owns the work: name, AP email, goodinvoice address, demo or own data; members = which company
              each account works in and as what (Admin or Clerk); invites = emails asked to join (teams.py).
              A local workspace without sign-in keeps its company profile in its own file (store.py).
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime

from . import db as database
from .config import DATA

SHARED_DB = DATA / "shared.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_cache (
  file_hash TEXT, model_id TEXT, fields_json TEXT, usage_json TEXT, latency_ms INTEGER, input_mode TEXT,
  created_at TEXT, PRIMARY KEY (file_hash, model_id));
CREATE TABLE IF NOT EXISTS ai_usage (day TEXT PRIMARY KEY, fresh_reads INTEGER);
CREATE TABLE IF NOT EXISTS ai_failures (day TEXT, model_id TEXT, quota_errors INTEGER, PRIMARY KEY (day, model_id));
CREATE TABLE IF NOT EXISTS eval_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, reader TEXT, started_at TEXT, summary_json TEXT, results_json TEXT);
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))), kind TEXT NOT NULL, auth_user_id TEXT UNIQUE,
  email TEXT, display_name TEXT, created_at TEXT, last_seen_at TEXT,
  company_name TEXT NOT NULL DEFAULT 'Wide World Importers',
  uses_own_data INTEGER NOT NULL DEFAULT 0, inbox_code TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS companies (
  id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))), name TEXT NOT NULL DEFAULT '',
  ap_email TEXT NOT NULL DEFAULT '', uses_own_data INTEGER NOT NULL DEFAULT 0,
  inbox_code TEXT UNIQUE DEFAULT (lower(hex(randomblob(6)))), created_at TEXT, updated_by TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS members (
  account_id TEXT PRIMARY KEY REFERENCES accounts (id) ON DELETE CASCADE,
  company_id TEXT NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('admin', 'clerk')), added_at TEXT);
CREATE TABLE IF NOT EXISTS invites (
  id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
  company_id TEXT NOT NULL REFERENCES companies (id) ON DELETE CASCADE, email TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin', 'clerk')), invited_by TEXT, created_at TEXT, expires_at TEXT,
  UNIQUE (company_id, email));
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  created_at TEXT, expires_at TEXT);
"""


@contextmanager
def connect():
    """One transaction on the shared tables."""
    if database.postgres_configured():
        with database.connect(database.SHARED) as c:
            yield c
        return
    with database.connect(SHARED_DB) as c:
        c.executescript(SCHEMA)
        # a shared.db made before the mailbox codes: give its accounts table the new column
        if "inbox_code" not in {row["name"] for row in c.execute("PRAGMA table_info(accounts)")}:
            c.execute("ALTER TABLE accounts ADD COLUMN inbox_code TEXT")
        yield c


def latest_eval(reader: str) -> dict | None:
    """Summary of the most recent accuracy evaluation of one reader ('none' = rules reader), or None."""
    with connect() as c:
        row = c.execute("SELECT summary_json FROM eval_runs WHERE reader = ? ORDER BY id DESC LIMIT 1",
                        (reader,)).fetchone()
    return json.loads(row["summary_json"]) if row else None


def save_eval(reader: str, summary: dict, results: list[dict]) -> None:
    """Keep one accuracy evaluation (the picker's badges and the Accuracy tab's history read these)."""
    with connect() as c:
        c.execute("INSERT INTO eval_runs (reader, started_at, summary_json, results_json) VALUES (?,?,?,?)",
                  (reader, datetime.now().isoformat(timespec="seconds"), json.dumps(summary), json.dumps(results)))


def eval_runs(limit: int = 50) -> list[dict]:
    """The most recent evaluations, newest first, with summary and per-invoice results decoded."""
    with connect() as c:
        rows = c.execute("SELECT * FROM eval_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": r["id"], "reader": r["reader"], "started_at": r["started_at"],
             "summary": json.loads(r["summary_json"]), "results": json.loads(r["results_json"])} for r in rows]
