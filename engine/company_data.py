"""Your company and your own data.

Every workspace starts on the demo company (Wide World Importers) and its suppliers and purchase orders.
A company can set its own name (invoices must then be billed to that name), and replace the demo suppliers and
POs with its own from two CSV files. Going back to the demo restores the demo data. In Supabase the profile is the
person's company (teams.py); a local file keeps it in its one accounts row. Each change records who made it.

Switching data starts a clean workspace: processed invoices, the work queue and the ledger refer to the old
suppliers, so they are cleared with them. Nothing is changed unless both files pass every check.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import datetime, timezone

from . import db as database
from . import shared, store, taxid, teams
from .config import BUYER
from .parse import norm_po, to_date

VENDORS_TEMPLATE = """vendor_id,vendor_name,tax_id,bank_account,routing_number,payment_terms_days,city,state,phone_on_file,category
S001,Bayside Packaging LLC,94-3187265,40012345678,121000358,30,Oakland,CA,(510) 555-0142,Packaging
S002,Prairie Foods Inc,,6012345678901,071000013,15,Chicago,IL,(312) 555-0187,Food
"""
POS_TEMPLATE = """po_number,vendor_id,po_date,description,amount_ex_tax,status
PO-2026-0001,S001,2026-12-01,Corrugated boxes 5-ply (2000 units),5000.00,Open
PO-2026-0002,S002,2026-12-02,Rice 25 lb bags (100 bags),1200.50,Open
"""

VENDOR_COLUMNS = ("vendor_id", "vendor_name", "tax_id", "bank_account", "routing_number")   # required columns
VENDOR_BLANK_OK = ("tax_id",)      # US suppliers often leave the EIN off: it may be empty
VENDOR_OPTIONAL = ("payment_terms_days", "city", "state", "phone_on_file", "category")
PO_COLUMNS = ("po_number", "vendor_id", "po_date", "description", "amount_ex_tax")
PO_OPTIONAL = ("status",)
MAX_ROWS = 20_000            # per file: keeps an import quick and the free database small
DEFAULT_TERMS_DAYS = 30
EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")
BANK_ACCOUNT = re.compile(r"\d{6,17}")
RANDOM_CODE = re.compile(r"[0-9a-f]{12}")     # what every mailbox code starts as, until the company has a name
LEGAL_SUFFIXES = {"inc", "incorporated", "llc", "llp", "lp", "ltd", "limited", "co", "corp", "corporation",
                  "company", "plc"}


# ---------------- the company ----------------
def _profile(db) -> tuple[str, str, str]:
    """Where the company profile lives: (table, its name column, the row). The person's company in Supabase,
    the one accounts row of a local file."""
    if database.is_postgres(db):
        return "companies", "name", "id = goodinvoice.my_company()"
    return "accounts", "company_name", "id = 1"


def company(db) -> dict:
    """Who the invoices must be billed to: {name, uses_own_data, ap_email, updated_by, updated_at}. ap_email is the
    mailbox vendors send invoices to ('' until set), which forwards them to the app."""
    store.ensure(db)
    table, name, row_is = _profile(db)
    with store.conn(db) as c:
        row = c.execute(f"SELECT {name} AS name, uses_own_data, ap_email, updated_by, updated_at FROM {table} "
                        f"WHERE {row_is}").fetchone()
    if not row:   # a local file nobody has changed yet
        return {"name": BUYER["name"], "uses_own_data": False, "ap_email": "", "updated_by": "", "updated_at": ""}
    return {"name": row["name"], "uses_own_data": bool(row["uses_own_data"]), "ap_email": row["ap_email"] or "",
            "updated_by": row["updated_by"] or "", "updated_at": row["updated_at"] or ""}


def set_company(db, name: str, ap_email: str = "") -> None:
    """Change the company the invoices are billed to, and its AP mailbox (optional). Raises ValueError with a
    message for the person."""
    teams.require_admin(db, "change the company")
    name = (name or "").strip()
    ap_email = (ap_email or "").strip().lower()
    # a blank name would leave the checks and emails saying nothing about who is billed
    if not name:
        raise ValueError("Enter your company name.")
    # the forwarding steps name this mailbox: a typo would send the person to set up the wrong one
    if ap_email and not EMAIL.fullmatch(ap_email):
        raise ValueError(f"{ap_email} is not an email address. Check for typos.")
    store.ensure(db)
    with store.conn(db) as c:
        _update_profile(c, db, name=name, ap_email=ap_email)
    _name_mailbox(db, name)


def _update_profile(c, db, **values) -> None:
    """Change the company profile (name, ap_email, uses_own_data), recording who did it and when."""
    make_local_row(c, db)
    table, name_column, row_is = _profile(db)
    values = {(name_column if k == "name" else k): v for k, v in values.items()}
    values.update(updated_by=teams.who(db), updated_at=datetime.now(timezone.utc).isoformat())
    c.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in values)} WHERE {row_is}", tuple(values.values()))


def mailbox_code(name: str) -> str:
    """The readable form of a company name for its goodinvoice address: lower case letters and digits joined by
    hyphens, without a trailing Inc, LLC and the like, at most 30 characters, so it can never change a Gmail
    search. Acme Traders Inc. gives acme-traders. Empty when nothing is left."""
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain)
    while len(words) > 1 and words[-1] in LEGAL_SUFFIXES:
        words.pop()
    return "-".join(words)[:30].strip("-")


def name_mailbox(c, table: str, row_id, name: str) -> None:
    """Swap a company's random mailbox code for its readable one, once: acme-traders, or acme-traders-2 when
    another company has it. Vendors may already send to a readable code, so it never changes after."""
    row = c.execute(f"SELECT inbox_code FROM {table} WHERE id = ?", (row_id,)).fetchone()
    base = mailbox_code(name)
    if not row or not base or (row["inbox_code"] and not RANDOM_CODE.fullmatch(row["inbox_code"])):
        return
    for n in range(1, 100):
        candidate = base if n == 1 else f"{base}-{n}"
        owner = c.execute(f"SELECT id FROM {table} WHERE inbox_code = ?", (candidate,)).fetchone()
        if owner is None or owner["id"] == row_id:
            c.execute(f"UPDATE {table} SET inbox_code = ? WHERE id = ?", (candidate, row_id))
            return


def _name_mailbox(db, name: str) -> None:
    if not database.is_postgres(db):
        with store.conn(db) as c:
            name_mailbox(c, "accounts", 1, name)
        return
    # the code must be unique across companies, which only the server sees: it sets it, for this company only
    with store.conn(db) as c:
        company_id = c.execute("SELECT goodinvoice.my_company() AS id").fetchone()["id"]
    with shared.connect() as c:
        name_mailbox(c, "companies", company_id, name)


def make_local_row(c, db) -> None:
    """A local file gets its one accounts row the first time it is changed (Supabase makes it at sign-up)."""
    if not database.is_postgres(db):
        c.execute("INSERT INTO accounts (id, company_name) VALUES (1, ?) ON CONFLICT (id) DO NOTHING",
                  (BUYER["name"],))


def _clear_workspace(c, db) -> None:
    """Delete the workspace's own rows: its work and its master data (in Supabase, never the demo rows)."""
    mine = " WHERE tenant_id = goodinvoice.my_company()" if database.is_postgres(db) else ""
    for table in ("resolutions", "stages", "runs", "ledger", "po_lines", "purchase_orders", "vendors"):
        c.execute(f"DELETE FROM {table}{mine}")


# ---------------- reading the two files ----------------
def _rows(text: str, file: str, required: tuple, optional: tuple, errors: list) -> list[dict]:
    """The file's rows as dicts, numbered as a spreadsheet shows them (header = row 1). Adds an error and returns
    [] if the file can't be used at all."""
    reader = csv.DictReader(io.StringIO((text or "").lstrip("﻿")))
    header = [h.strip().lower() for h in reader.fieldnames or []]
    missing = [col for col in required if col not in header]
    for col in missing:
        errors.append(f"{file}: missing column {col}.")
    if missing:
        return []
    rows = []
    for n, raw in enumerate(reader, start=2):
        if None in raw:   # more cells than headings: usually an unquoted comma inside a value
            errors.append(f"{file} row {n}: more values than columns. Put quotes around values that contain commas.")
            continue
        row = {k.strip().lower(): (v or "").strip() for k, v in raw.items()}
        if any(row.values()):
            rows.append({"_row": n, **{col: row.get(col, "") for col in required + optional}})
    if not rows and not errors:
        errors.append(f"{file} has no rows.")
    if len(rows) > MAX_ROWS:
        errors.append(f"{file} has {len(rows):,} rows; the limit is {MAX_ROWS:,}.")
    return rows


def _amount(text: str) -> float | None:
    """120,000.50 or $120000.5 as a number; None if it isn't one."""
    try:
        return float(re.sub(r"[,\s$]", "", text))
    except ValueError:
        return None


def _check_vendors(rows: list[dict], errors: list) -> dict[str, dict]:
    file, seen = "vendors.csv", {}
    for r in rows:
        at = f"{file} row {r['_row']}"
        for col in VENDOR_COLUMNS:
            if not r[col] and col not in VENDOR_BLANK_OK:
                errors.append(f"{at}, {col}: empty.")
        r["tax_id"] = r["tax_id"].replace(" ", "")
        r["bank_account"], r["routing_number"] = r["bank_account"].replace(" ", ""), r["routing_number"].replace(" ", "")
        r["state"] = r["state"].upper()
        # the vendor check matches invoices on the EIN: a wrong one would hold every invoice from this supplier
        if r["tax_id"] and not taxid.is_valid_ein(r["tax_id"]):
            errors.append(f"{at}, tax_id: {r['tax_id']} is not a valid EIN (like 94-1234567).")
        # bank details are compared on every invoice to catch a changed account: they must be real ones
        if r["bank_account"] and not BANK_ACCOUNT.fullmatch(r["bank_account"]):
            errors.append(f"{at}, bank_account: {r['bank_account']} should be 6 to 17 digits.")
        if r["routing_number"] and not taxid.is_valid_routing(r["routing_number"]):
            errors.append(f"{at}, routing_number: {r['routing_number']} is not a valid 9-digit routing number.")
        if r["payment_terms_days"] and not r["payment_terms_days"].isdigit():
            errors.append(f"{at}, payment_terms_days: {r['payment_terms_days']} is not a whole number of days.")
        # two rows with one id would make the supplier ambiguous
        if r["vendor_id"] in seen:
            errors.append(f"{at}, vendor_id: {r['vendor_id']} appears twice (first on row {seen[r['vendor_id']]['_row']}).")
        elif r["vendor_id"]:
            seen[r["vendor_id"]] = r
    return seen


def _check_pos(rows: list[dict], vendors: dict | None, errors: list) -> None:
    file, seen = "purchase_orders.csv", {}
    for r in rows:
        at = f"{file} row {r['_row']}"
        for col in PO_COLUMNS:
            if not r[col]:
                errors.append(f"{at}, {col}: empty.")
        # invoices are matched on the normalised number, so PO/2026/7 and PO-2026-0007 are the same PO
        key = norm_po(r["po_number"]) if r["po_number"] else None
        if key in seen:
            errors.append(f"{at}, po_number: {key} appears twice (first on row {seen[key]}).")
        elif key:
            seen[key] = r["_row"]
        r["po_number"] = key
        if vendors is not None and r["vendor_id"] and r["vendor_id"] not in vendors:
            errors.append(f"{at}, vendor_id: {r['vendor_id']} is not in vendors.csv.")
        r["po_date_iso"] = to_date(r["po_date"])
        if r["po_date"] and not r["po_date_iso"]:
            errors.append(f"{at}, po_date: {r['po_date']} is not a date (use 2026-12-01 or 12/01/2026).")
        # the amount check compares each invoice with what is left on the PO
        r["amount"] = _amount(r["amount_ex_tax"]) if r["amount_ex_tax"] else None
        if r["amount_ex_tax"] and (r["amount"] is None or r["amount"] <= 0):
            errors.append(f'{at}, amount_ex_tax: "{r["amount_ex_tax"]}" is not an amount above zero.')
        r["status"] = (r["status"] or "Open").capitalize()
        if r["status"] not in ("Open", "Closed"):
            errors.append(f"{at}, status: {r['status']} should be Open or Closed.")


def _parse(vendors_csv: str, pos_csv: str) -> tuple[list[str], list[dict], list[dict]]:
    errors = []
    vendor_rows = _rows(vendors_csv, "vendors.csv", VENDOR_COLUMNS, VENDOR_OPTIONAL, errors)
    po_rows = _rows(pos_csv, "purchase_orders.csv", PO_COLUMNS, PO_OPTIONAL, errors)
    vendors = _check_vendors(vendor_rows, errors)
    _check_pos(po_rows, vendors if vendor_rows else None, errors)   # no usable vendors.csv: don't flag every PO
    return errors, vendor_rows, po_rows


def validate_import(vendors_csv: str, pos_csv: str) -> list[str]:
    """Every problem in the two files, each naming its file, row and column. Empty means they can be imported."""
    return _parse(vendors_csv, pos_csv)[0]


# ---------------- switching data ----------------
def import_own_data(db, vendors_csv: str, pos_csv: str) -> list[str]:
    """Replace the workspace's suppliers and POs with these files, in one transaction. Returns the problems
    found; if there are any, nothing is changed."""
    teams.require_admin(db, "import suppliers and POs")
    errors, vendor_rows, po_rows = _parse(vendors_csv, pos_csv)
    if errors:
        return errors
    store.ensure(db)
    with store.conn(db) as c:
        _clear_workspace(c, db)
        c.executemany("INSERT INTO vendors (vendor_id, vendor_name, tax_id, city, state, bank_account, "
                      "routing_number, approved, phone_on_file, payment_terms_days, category) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      [(r["vendor_id"], r["vendor_name"], r["tax_id"], r["city"], r["state"],
                        r["bank_account"], r["routing_number"], "yes", r["phone_on_file"],
                        int(r["payment_terms_days"] or DEFAULT_TERMS_DAYS), r["category"]) for r in vendor_rows])
        c.executemany("INSERT INTO purchase_orders (po_number, vendor_id, po_date, description, amount_ex_tax, status) "
                      "VALUES (?, ?, ?, ?, ?, ?)",
                      [(r["po_number"], r["vendor_id"], r["po_date_iso"], r["description"], r["amount"], r["status"])
                       for r in po_rows])
        _update_profile(c, db, uses_own_data=True)
    return []


def use_demo_data(db) -> None:
    """Go back to the demo company: its name (the sample invoices are billed to it), suppliers and POs."""
    teams.require_admin(db, "switch to the demo data")
    store.ensure(db)
    with store.conn(db) as c:
        _clear_workspace(c, db)
        _update_profile(c, db, name=BUYER["name"], uses_own_data=False)
    if not database.is_postgres(db):
        store.reset(db)   # a local file reloads the demo data from data/*.csv; Supabase shows its shared demo rows
