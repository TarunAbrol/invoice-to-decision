"""The shared database (data/shared.db): what is global across visitors.

ai_cache    = AI reads, keyed by (file hash, model id), so the same invoice is never paid for twice.
ai_usage    = fresh AI reads per day, for the daily limit that protects the owner's keys.
ai_failures = quota errors per model per day; a model with 3 is hidden for the rest of the day.
eval_runs   = accuracy evaluations, one row per reader per run.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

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
"""


@contextmanager
def connect():
    SHARED_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(SHARED_DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.executescript(SCHEMA)
        yield c
        c.commit()
    finally:
        c.close()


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
