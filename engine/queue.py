"""The work queue: runs that need a person, and what that person decided.

REVIEW and HOLD runs wait here, and so do REJECTs until someone marks the vendor email as sent. A person
resolves each item with a reason (at least 5 characters). Every action is stored in `resolutions`; nothing
is deleted. Approvals made here add a ledger row, so duplicate checks and PO balances see them.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import store
from .rules import rs

MIN_REASON = 5

# What a person may do with each kind of decision, in the order the buttons appear.
ACTIONS = {
    "REVIEW": ["approve", "reject", "approve_partial"],
    "HOLD": ["keep_hold", "release", "reject_fraud"],
    "REJECT": ["mark_email_sent"],
}
ACTION_LABELS = {
    "approve": "Approve", "reject": "Reject", "approve_partial": "Approve partial",
    "keep_hold": "Keep on hold", "release": "Release", "reject_fraud": "Reject as fraud",
    "mark_email_sent": "Mark email sent",
}
RELEASE_CONFIRMATION = ("I called the vendor on the number in the vendor master and confirmed the change")


def over_billing(result: dict) -> dict | None:
    """The failed 'Amount vs PO' check, when the invoice goes past what is left on its PO."""
    return next((c for c in result.get("checks", [])
                 if c["id"] == "amount" and c["outcome"] == "fail" and "over_by" in (c.get("data") or {})), None)


def allowed_actions(result: dict) -> list[str]:
    """Approve partial only makes sense when the invoice over-bills its PO."""
    actions = ACTIONS.get(result.get("decision"), [])
    return [a for a in actions if a != "approve_partial" or over_billing(result)]


def _run(db: Path, run_id: int) -> dict | None:
    rows = store.q(db, "SELECT * FROM runs WHERE id=?", (run_id,))
    return rows[0] if rows else None


def open_items(db: Path) -> list[dict]:
    """Everything waiting for a person, oldest first, with what can be done and what has been done."""
    items = []
    for row in store.q(db, "SELECT * FROM runs WHERE queue_status='open' ORDER BY id"):
        result = json.loads(row["result_json"])
        items.append({"run_id": row["id"], "decision": row["decision"], "file_name": row["file_name"],
                      "vendor": row["vendor"], "invoice_number": row["invoice_number"], "total": row["total"],
                      "headline": row["headline"], "started_at": row["started_at"], "file_hash": row["file_hash"], "result": result,
                      "actions": allowed_actions(result), "resolutions": store.resolutions(db, row["id"])})
    return items


def counts(items: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i["decision"]] = out.get(i["decision"], 0) + 1
    return out


def _ledger_row(db: Path, run_id: int, result: dict, action: str, reason: str) -> tuple[dict | None, str]:
    """The ledger row an action adds (None if it adds none), and its status."""
    f = result.get("fields") or {}
    row = {"vendor_id": result.get("vendor_id"), "invoice_number": f.get("invoice_number"),
           "invoice_date": f.get("invoice_date"), "po_number": result.get("po_matched"), "subtotal": f.get("subtotal"),
           "tax": f.get("tax_total"), "total": f.get("total"), "source_run": run_id}
    if action == "approve":
        return {**row, "note": f"Approved by reviewer: {reason}"}, "Approved"
    if action == "release":
        return {**row, "note": f"Released on hold: {RELEASE_CONFIRMATION}. {reason}"}, "Approved"
    if action == "approve_partial":
        # Approve only what is left on the PO now; the excess stays unpaid until the vendor sorts it out.
        po = next((p for p in store.purchase_orders(db) if p["po_number"] == result.get("po_matched")), None)
        remaining = round(po["amount_ex_tax"] - po["invoiced_to_date"], 2) if po else 0
        subtotal = f.get("subtotal") or 0
        if remaining <= 0 or not subtotal:
            raise ValueError("Nothing is left on this PO to approve.")
        tax = round((f.get("tax_total") or 0) * remaining / subtotal, 2)  # GST in proportion to what is approved
        note = (f"Partial approval: {rs(remaining)} of {rs(subtotal)} approved; {rs(subtotal - remaining)} over the "
                f"PO held. Reviewer: {reason}")
        return {**row, "subtotal": remaining, "tax": tax, "total": round(remaining + tax, 2), "note": note}, \
            "Approved (partial)"
    return None, ""


def resolve(db: Path, run_id: int, action: str, reason: str | None, *, confirmed_call: bool = False) -> dict:
    """Record a person's decision on a queued run. Raises ValueError (and changes nothing) if it isn't allowed."""
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise ValueError(f"Give a reason of at least {MIN_REASON} characters.")
    row = _run(db, run_id)
    if row is None:
        raise ValueError(f"No such run: #{run_id}.")
    if row["queue_status"] != "open":
        raise ValueError("This item has already been resolved.")
    result = json.loads(row["result_json"])
    if action not in allowed_actions(result):
        raise ValueError(f"'{ACTION_LABELS.get(action, action)}' isn't available for a {row['decision']} item.")
    if action == "release" and not confirmed_call:
        # A changed bank account is the classic invoice fraud: only a call to the known number clears it.
        raise ValueError("Before releasing, confirm you called the vendor on the number in the vendor master.")

    ledger_row, status = _ledger_row(db, run_id, result, action, reason)
    resolution = {"run_id": run_id, "action": action, "reason": reason,
                  "amount": ledger_row["total"] if ledger_row else None,
                  "created_at": datetime.now().isoformat(timespec="seconds")}
    with store.conn(db) as c:  # one transaction: all of it happens, or none of it
        if action != "keep_hold":
            # Only one resolution can close an item, even if the form is submitted twice at once.
            closed = c.execute("UPDATE runs SET queue_status='resolved' WHERE id=? AND queue_status='open'", (run_id,))
            if closed.rowcount == 0:
                raise ValueError("This item has already been resolved.")
        if ledger_row:
            store.insert_ledger_row(c, ledger_row, status)
        c.execute("INSERT INTO resolutions (run_id, action, reason, amount, created_at) VALUES (?,?,?,?,?)",
                  (run_id, action, reason, resolution["amount"], resolution["created_at"]))
    return resolution
