"""Your company and your own data.

Every workspace starts on the demo company (Wide World Importers India) and its suppliers and purchase orders.
An account can set its own company name and GSTIN (invoices must then be billed to that GSTIN), and replace the
demo suppliers and POs with its own from two CSV files. Going back to the demo restores the demo data.

Switching data starts a clean workspace: processed invoices, the work queue and the ledger refer to the old
suppliers, so they are cleared with them. Nothing is changed unless both files pass every check.
"""
from __future__ import annotations

import csv
import io
import re

from . import db as database
from . import gst, store
from .config import BUYER
from .parse import norm_po, to_date

VENDORS_TEMPLATE = """vendor_id,vendor_name,gstin,bank_account,ifsc,payment_terms_days,city,phone_on_file,category
S001,Shree Packaging Pvt Ltd,29AAKCS4321K1Z1,50200012345678,HDFC0001234,30,Bengaluru,+91 80 4123 4567,Packaging
S002,Kaveri Foods LLP,33AAPFK7777L1ZH,6012345678901,ICIC0004321,15,Chennai,+91 44 2345 6789,Food
"""
POS_TEMPLATE = """po_number,vendor_id,po_date,description,amount_ex_tax,status
PO-2026-0001,S001,2026-12-01,Corrugated boxes 5-ply (2000 units),50000.00,Open
PO-2026-0002,S002,2026-12-02,Rice 25 kg bags (100 bags),120000.50,Open
"""

VENDOR_COLUMNS = ("vendor_id", "vendor_name", "gstin", "bank_account", "ifsc")     # required
VENDOR_OPTIONAL = ("payment_terms_days", "city", "phone_on_file", "category")
PO_COLUMNS = ("po_number", "vendor_id", "po_date", "description", "amount_ex_tax")
PO_OPTIONAL = ("status",)
MAX_ROWS = 20_000            # per file: keeps an import quick and the free database small
DEFAULT_TERMS_DAYS = 30
IFSC = re.compile(r"[A-Z]{4}0[A-Z0-9]{6}")
EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")
BANK_ACCOUNT = re.compile(r"\d{9,18}")


# ---------------- the company ----------------
def _this_account(db) -> str:
    """The workspace's row in accounts: the signed-in account in Supabase, the only row of a local file."""
    return "id = auth.uid()" if database.is_postgres(db) else "id = 1"


def company(db) -> dict:
    """Who the invoices must be billed to: {name, gstin, state_code, uses_own_data, ap_email}. ap_email is the
    mailbox vendors send invoices to ('' until set), which forwards them to the app."""
    store.ensure(db)
    with store.conn(db) as c:
        row = c.execute("SELECT company_name, company_gstin, company_state, uses_own_data, ap_email FROM accounts "
                        f"WHERE {_this_account(db)}").fetchone()
    if not row:   # a local file nobody has changed yet
        return {"name": BUYER["name"], "gstin": BUYER["gstin"], "state_code": BUYER["state_code"],
                "uses_own_data": False, "ap_email": ""}
    return {"name": row["company_name"], "gstin": row["company_gstin"], "state_code": row["company_state"],
            "uses_own_data": bool(row["uses_own_data"]), "ap_email": row["ap_email"] or ""}


def set_company(db, name: str, gstin: str, ap_email: str = "") -> None:
    """Change the company the invoices are billed to, and its AP mailbox (optional). Raises ValueError with a
    message for the person."""
    name, gstin = (name or "").strip(), re.sub(r"\s", "", gstin or "").upper()
    ap_email = (ap_email or "").strip().lower()
    # a blank name would leave the checks and emails saying nothing about who is billed
    if not name:
        raise ValueError("Enter your company name.")
    # a mistyped GSTIN would warn "not billed to us" on every invoice
    if not gst.is_valid(gstin):
        raise ValueError(f"{gstin or 'That'} is not a valid GSTIN (15 characters with a checksum). Check for typos.")
    # the forwarding steps name this mailbox: a typo would send the person to set up the wrong one
    if ap_email and not EMAIL.fullmatch(ap_email):
        raise ValueError(f"{ap_email} is not an email address. Check for typos.")
    store.ensure(db)
    with store.conn(db) as c:
        _set_profile(c, db, name, gstin, gstin[:2])
        c.execute(f"UPDATE accounts SET ap_email = ? WHERE {_this_account(db)}", (ap_email,))


def _set_profile(c, db, name: str, gstin: str, state_code: str) -> None:
    make_local_row(c, db)
    c.execute(f"UPDATE accounts SET company_name = ?, company_gstin = ?, company_state = ? WHERE {_this_account(db)}",
              (name, gstin, state_code))


def make_local_row(c, db) -> None:
    """A local file gets its one accounts row the first time it is changed (Supabase makes it at sign-up)."""
    if not database.is_postgres(db):
        c.execute("INSERT INTO accounts (id, company_name, company_gstin, company_state) VALUES (1, ?, ?, ?) "
                  "ON CONFLICT (id) DO NOTHING", (BUYER["name"], BUYER["gstin"], BUYER["state_code"]))


def _set_own_data(c, db, own: bool) -> None:
    make_local_row(c, db)
    c.execute(f"UPDATE accounts SET uses_own_data = ? WHERE {_this_account(db)}", (own,))


def _clear_workspace(c, db) -> None:
    """Delete the workspace's own rows: its work and its master data (in Supabase, never the demo rows)."""
    mine = " WHERE tenant_id = auth.uid()" if database.is_postgres(db) else ""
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
    """1,20,000.50 or ₹120000.5 as a number; None if it isn't one."""
    try:
        return float(re.sub(r"[,\s₹]|^Rs\.?", "", text))
    except ValueError:
        return None


def _check_vendors(rows: list[dict], errors: list) -> dict[str, dict]:
    file, seen = "vendors.csv", {}
    for r in rows:
        at = f"{file} row {r['_row']}"
        for col in VENDOR_COLUMNS:
            if not r[col]:
                errors.append(f"{at}, {col}: empty.")
        r["gstin"], r["ifsc"] = r["gstin"].upper().replace(" ", ""), r["ifsc"].upper().replace(" ", "")
        r["bank_account"] = r["bank_account"].replace(" ", "")
        # the vendor check matches invoices on GSTIN: a wrong one sends every invoice from this supplier to review
        if r["gstin"] and not gst.is_valid(r["gstin"]):
            errors.append(f"{at}, gstin: {r['gstin']} is not a valid GSTIN.")
        # bank details are compared on every invoice to catch a changed account: they must be real ones
        if r["bank_account"] and not BANK_ACCOUNT.fullmatch(r["bank_account"]):
            errors.append(f"{at}, bank_account: {r['bank_account']} should be 9 to 18 digits.")
        if r["ifsc"] and not IFSC.fullmatch(r["ifsc"]):
            errors.append(f"{at}, ifsc: {r['ifsc']} should look like HDFC0001234.")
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
            errors.append(f"{at}, po_date: {r['po_date']} is not a date (use 2026-12-01 or 01-12-2026).")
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
    errors, vendor_rows, po_rows = _parse(vendors_csv, pos_csv)
    if errors:
        return errors
    store.ensure(db)
    with store.conn(db) as c:
        _clear_workspace(c, db)
        c.executemany("INSERT INTO vendors (vendor_id, vendor_name, gstin, city, state_code, bank_account, ifsc, "
                      "approved, phone_on_file, payment_terms_days, category) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      [(r["vendor_id"], r["vendor_name"], r["gstin"], r["city"], gst.state_code(r["gstin"]),
                        r["bank_account"], r["ifsc"], "yes", r["phone_on_file"],
                        int(r["payment_terms_days"] or DEFAULT_TERMS_DAYS), r["category"]) for r in vendor_rows])
        c.executemany("INSERT INTO purchase_orders (po_number, vendor_id, po_date, description, amount_ex_tax, status) "
                      "VALUES (?, ?, ?, ?, ?, ?)",
                      [(r["po_number"], r["vendor_id"], r["po_date_iso"], r["description"], r["amount"], r["status"])
                       for r in po_rows])
        _set_own_data(c, db, True)
    return []


def use_demo_data(db) -> None:
    """Go back to the demo company: its name and GSTIN (the sample invoices are billed to it), suppliers and POs."""
    store.ensure(db)
    with store.conn(db) as c:
        _clear_workspace(c, db)
        _set_profile(c, db, BUYER["name"], BUYER["gstin"], BUYER["state_code"])
        _set_own_data(c, db, False)
    if not database.is_postgres(db):
        store.reset(db)   # a local file reloads the demo data from data/*.csv; Supabase shows its shared demo rows
