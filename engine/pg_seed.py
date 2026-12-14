"""Housekeeping for the Supabase database, run by the app's server (not as any account).

ensure_demo_rows()   loads the demo company (Wide World Importers India) from the bundled CSVs the first time
                     the app starts on a new database. An advisory lock makes sure two app instances starting
                     together load it once.
delete_idle_guests() removes guest accounts unused for 7 days, with everything they made, at most once an
                     hour per app instance.
"""
from __future__ import annotations

import csv
import time

from . import db as database
from .config import DATA

# Bundled CSVs in load order, and the columns that hold numbers (everything else is text).
DEMO_FILES = [("vendors", "vendors.csv"), ("purchase_orders", "purchase_orders.csv"),
              ("po_lines", "po_lines.csv"), ("ledger", "ledger_seed.csv")]
WHOLE_NUMBERS = {"payment_terms_days", "line_no", "quantity", "source_run"}
DECIMALS = {"amount_ex_tax", "unit_price", "amount", "subtotal", "tax", "total"}
GUEST_IDLE_DAYS = 7
CLEANUP_EVERY_SECONDS = 3600

_last_cleanup: float | None = None


def _typed(column: str, value: str):
    if value == "":
        return None
    if column in WHOLE_NUMBERS:
        return int(value)
    if column in DECIMALS:
        return float(value)
    return value


def demo_tables() -> list[tuple[str, list[str], list[tuple]]]:
    """(table, columns, rows) for each bundled CSV, with numbers as numbers and blanks as NULL."""
    out = []
    for table, file in DEMO_FILES:
        with open(DATA / file, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            columns = list(reader.fieldnames or [])
            rows = [tuple(_typed(c, r[c]) for c in columns) for r in reader]
        out.append((table, columns, rows))
    return out


def ensure_demo_rows() -> bool:
    """Load the demo company if the database doesn't have it yet. True when it was loaded now."""
    with database.connect(database.SHARED) as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext(?))", ("goodinvoice.demo_rows",))
        if c.execute("SELECT COUNT(*) AS n FROM vendors WHERE tenant_id IS NULL").fetchone()["n"]:
            return False
        for table, columns, rows in demo_tables():
            # No account is set on this connection, so tenant_id defaults to NULL: the shared demo rows.
            c.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                          rows)
    return True


def _delete_idle_guests(days: int) -> int:
    with database.connect(database.SHARED) as c:
        if not c.execute("SELECT pg_try_advisory_xact_lock(hashtext(?)) AS ok",
                         ("goodinvoice.guest_cleanup",)).fetchone()["ok"]:
            return 0              # another app instance is cleaning up right now
        return c.execute("DELETE FROM accounts WHERE kind = 'guest' "
                         "AND last_seen_at < now() - make_interval(days => ?)", (days,)).rowcount


def delete_idle_guests(now: float | None = None) -> int:
    """Delete guest accounts idle for a week (their runs, ledger rows and sessions go with them). Does nothing if
    this app instance already cleaned up within the hour. Returns how many guests were deleted."""
    global _last_cleanup
    now = time.time() if now is None else now
    if _last_cleanup is not None and now - _last_cleanup < CLEANUP_EVERY_SECONDS:
        return 0
    _last_cleanup = now
    return _delete_idle_guests(GUEST_IDLE_DAYS)
