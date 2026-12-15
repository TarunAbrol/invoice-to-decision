"""Housekeeping for the Supabase database, run by the app's server (not as any account).

ensure_demo_rows()   loads the demo company (Wide World Importers) from the bundled CSVs the first time the app
                     starts on a new database, and replaces it when the bundled suppliers have changed (as when
                     the India demo became the US one). An advisory lock makes sure two app instances starting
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


def demo_suppliers() -> list[tuple]:
    """(vendor_id, vendor_name, tax_id) of every bundled demo supplier."""
    table, columns, rows = demo_tables()[0]
    return [(r[columns.index("vendor_id")], r[columns.index("vendor_name")], r[columns.index("tax_id")]) for r in rows]


def demo_is_current(in_database: list[tuple]) -> bool:
    """The database's demo suppliers are exactly the bundled ones (so its POs and ledger are too)."""
    return bool(in_database) and sorted(in_database) == sorted(demo_suppliers())


def ensure_demo_rows() -> bool:
    """Load the demo company if the database doesn't have it, or has an older one. True when it was loaded now."""
    with database.connect(database.SHARED) as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext(?))", ("goodinvoice.demo_rows",))
        have = [(r["vendor_id"], r["vendor_name"], r["tax_id"]) for r in
                c.execute("SELECT vendor_id, vendor_name, tax_id FROM vendors WHERE tenant_id IS NULL").fetchall()]
        if demo_is_current(have):
            return False
        for table, _, _ in reversed(demo_tables()):   # an older demo: only the shared rows (tenant_id NULL) go
            c.execute(f"DELETE FROM {table} WHERE tenant_id IS NULL")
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
        # a guest's demo company is theirs alone (guests can't invite), so it goes with them
        c.execute("DELETE FROM companies WHERE id IN (SELECT m.company_id FROM members m "
                  "JOIN accounts a ON a.id = m.account_id WHERE a.kind = 'guest' "
                  "AND a.last_seen_at < now() - make_interval(days => ?)) "
                  "AND NOT EXISTS (SELECT 1 FROM members o JOIN accounts oa ON oa.id = o.account_id "
                  "WHERE o.company_id = companies.id AND oa.kind <> 'guest')", (days,))
        return c.execute("DELETE FROM accounts WHERE kind = 'guest' "
                         "AND last_seen_at < now() - make_interval(days => ?)", (days,)).rowcount


def delete_idle_guests(now: float | None = None) -> int:
    """Delete guest accounts idle for a week, with their demo companies (runs, ledger rows, sessions). Does nothing if
    this app instance already cleaned up within the hour. Returns how many guests were deleted."""
    global _last_cleanup
    now = time.time() if now is None else now
    if _last_cleanup is not None and now - _last_cleanup < CLEANUP_EVERY_SECONDS:
        return 0
    _last_cleanup = now
    return _delete_idle_guests(GUEST_IDLE_DAYS)
