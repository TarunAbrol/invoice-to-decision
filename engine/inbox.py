"""Invoices that arrived by email, kept in the workspace.

Each workspace has a code that makes its own email address on the app's mailbox (engine/mailbox.py). Checking
mail fetches new emails sent to that address, and every PDF in them becomes an item that can be processed like
an upload. Emails are kept as received and never changed; whether one was processed is read from the runs (a run
of the same file), not stored on it. An account on the demo company also sees four bundled sample emails.

Storage is limited so the free database can't fill up: PDFs over a limit are noted, not kept.
"""
from __future__ import annotations

import json
import re
import logging
import secrets
from datetime import datetime, timezone
from functools import lru_cache

from . import company_data, mail, mailbox, store
from . import db as database
from .config import DATA, INVOICES
from .reader import file_sha256

ACCOUNT_LIMIT = 25 * 1024 * 1024     # bytes of email PDFs one account may keep
TOTAL_LIMIT = 200 * 1024 * 1024      # and all accounts together (the free database holds 500 MB)
LIST_LIMIT = 50                      # newest emails shown
FAILED = "Couldn't reach the mailbox. Try again in a minute."
NOT_SET_UP = "Email intake isn't set up on this server."
NO_PDF = "No PDF attached"
STORAGE_FULL = "Not kept: storage limit reached"
STATUS = {"APPROVE": "Approved", "REVIEW": "Review", "HOLD": "On hold", "REJECT": "Rejected"}

log = logging.getLogger(__name__)


def code(db) -> str:
    """The company's code on the mailbox: 12 random hex characters until the company is named in Settings, then
    its readable form (acme-traders). Supabase makes it with the company; a local file makes it here."""
    store.ensure(db)
    with store.conn(db) as c:
        if database.is_postgres(db):
            return c.execute("SELECT inbox_code FROM companies WHERE id = goodinvoice.my_company()"
                             ).fetchone()["inbox_code"]
        company_data.make_local_row(c, db)
        row = c.execute("SELECT inbox_code FROM accounts WHERE id = 1").fetchone()
        if row["inbox_code"]:
            return row["inbox_code"]
        new = secrets.token_hex(6)
        c.execute("UPDATE accounts SET inbox_code = ? WHERE id = 1", (new,))
        return new


def known_ids(db) -> set[str]:
    """Gmail ids of the emails this workspace has kept."""
    return {r["message_id"] for r in store.q(db, "SELECT DISTINCT message_id FROM inbox")}


def _bytes_kept(db) -> tuple[int, int]:
    """Bytes of email PDFs kept by this workspace, and by every account (in Supabase, read by the server)."""
    sql = "SELECT COALESCE(SUM(LENGTH(pdf)), 0) AS n FROM inbox"
    own = int(store.q(db, sql)[0]["n"])
    if not database.is_postgres(db):
        return own, own
    with database.connect(database.SHARED) as c:
        return own, int(c.execute(sql).fetchone()["n"])


def keep(db, message_id: str, email: mail.ParsedEmail) -> int:
    """Keep each PDF of an email as its own item (one item with a note when it has none). Returns how many items
    were added: 0 when the email was kept before."""
    own, total = _bytes_kept(db)
    parts = [(0, None, None, NO_PDF)] if not email.attachments else []
    for part_no, a in enumerate(email.attachments, start=1):
        data, note = a.data, a.note
        # past a storage limit the PDF is noted, not kept: one inbox must not fill the database for everyone
        if data is not None and (own + len(data) > ACCOUNT_LIMIT or total + len(data) > TOTAL_LIMIT):
            data, note = None, STORAGE_FULL
        if data is not None:
            own, total = own + len(data), total + len(data)
        parts.append((part_no, a.file_name, data, note))
    received = email.received_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    added = 0
    with store.conn(db) as c:
        for part_no, file_name, data, note in parts:
            added += c.execute(
                "INSERT INTO inbox (message_id, part_no, received_at, sender, subject, body, file_name, pdf, file_hash, "
                "note, po_refs) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                (message_id, part_no, received, email.sender, email.subject, email.body, file_name, data,
                 file_sha256(data) if data is not None else None, note, ",".join(email.po_refs))).rowcount
    return added


def check(db, connect=None) -> str | None:
    """Fetch new emails sent to this workspace's address and keep them. Returns a one-line message for the person
    when that failed, else None. connect: makes the IMAP connection (tests pass a fake)."""
    if not mailbox.configured():
        return NOT_SET_UP
    own_code = code(db)
    own_address = mailbox.address(own_code)
    try:
        fetched = mailbox.fetch(own_code, known_ids(db), connect)
    except mailbox.MailboxError as e:
        log.warning("Checking the mailbox failed: %s", e)        # the kind of failure only, never a secret
        return FAILED
    for message_id, raw in fetched:
        try:
            email = mail.parse_email(raw)
        except Exception as e:                                     # a broken email must not stop the others
            log.warning("Skipped an email that could not be read: %s", type(e).__name__)
            continue
        # Gmail's search found it, but it is kept only if it was sent to this account's own address
        if own_address.lower() in email.recipients:
            try:
                keep(db, message_id, email)
            except Exception as e:                                 # nor must one the database refuses
                log.warning("Could not keep an email: %s", type(e).__name__)
    return None


@lru_cache(maxsize=1)
def _sample_emails() -> tuple[dict, ...]:
    data = json.loads((DATA / "sample_emails.json").read_text(encoding="utf-8"))["emails"]
    out = []
    for n, e in enumerate(data, start=1):
        attached = e["attachment"]
        out.append({"key": f"sample-{n}", "sample": True, "received_at": e["received_at"], "sender": e["sender"],
                    "subject": e["subject"], "body": e["body"], "file_name": attached,
                    "file_hash": file_sha256((INVOICES / attached).read_bytes()) if attached else None,
                    "note": None if attached else NO_PDF,
                    "po_refs": mail.po_references(e["subject"] + "\n" + e["body"])})
    return tuple(out)


GMAIL_FORWARDING = "forwarding-noreply@google.com"


def forwarding_code(sender: str | None, subject: str | None) -> str | None:
    """The code in Gmail's "confirm forwarding" email, which arrives here when a company sets its AP mailbox to
    forward to its address: the person types it into Gmail to finish. None for any other email."""
    found = re.search(r"\(#(\d+)\)", subject or "")
    return found.group(1) if found and GMAIL_FORWARDING in (sender or "").lower() else None


def items(db) -> list[dict]:
    """What arrived, newest first, then (on the demo company) the sample emails. Each item has key, sample,
    received_at, sender, subject, body, file_name, file_hash, note, po_refs, forwarding_code (Gmail's confirmation
    code, or None) and status ('New' or the decision)."""
    rows = store.q(db, "SELECT id, received_at, sender, subject, body, file_name, file_hash, note, po_refs FROM inbox "
                       f"ORDER BY received_at DESC, id LIMIT {LIST_LIMIT}")
    own = [{"key": f"mail-{r['id']}", "sample": False, "received_at": r["received_at"], "sender": r["sender"],
            "subject": r["subject"], "body": r["body"], "file_name": r["file_name"], "file_hash": r["file_hash"],
            "note": r["note"], "po_refs": [p for p in (r["po_refs"] or "").split(",") if p]} for r in rows]
    samples = [] if company_data.company(db)["uses_own_data"] else [dict(s) for s in _sample_emails()]
    decisions = store.decisions_by_hash(db)
    for item in own + samples:
        item["status"] = STATUS.get(decisions.get(item["file_hash"]), "New")
        item["forwarding_code"] = None if item["sample"] else forwarding_code(item["sender"], item["subject"])
    return own + samples


def unprocessed(db) -> list[dict]:
    """Received emails (not the samples) whose PDF hasn't been processed yet, newest first, each file once: what
    Run all new runs."""
    out, seen = [], set()
    for item in items(db):
        if item["sample"] or item["status"] != "New" or not item["file_hash"] or item["note"] or item["forwarding_code"]:
            continue
        if item["file_hash"] not in seen:
            seen.add(item["file_hash"])
            out.append(item)
    return out


def pdf(db, key: str) -> bytes | None:
    """The PDF of one item, or None when it has none (no PDF, or not kept)."""
    if key.startswith("sample-"):
        attached = _sample_emails()[int(key.removeprefix("sample-")) - 1]["file_name"]
        return (INVOICES / attached).read_bytes() if attached else None
    rows = store.q(db, "SELECT pdf FROM inbox WHERE id = ?", (int(key.removeprefix("mail-")),))
    data = rows[0]["pdf"] if rows else None
    return bytes(data) if data is not None else None


def pdf_by_hash(db, file_hash: str | None) -> bytes | None:
    """A PDF this account kept from email, found by its content hash (for the Review preview), or None."""
    if not file_hash:
        return None
    rows = store.q(db, "SELECT pdf FROM inbox WHERE file_hash = ? AND pdf IS NOT NULL LIMIT 1", (file_hash,))
    return bytes(rows[0]["pdf"]) if rows else None
