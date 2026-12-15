"""The work queue: runs that need a person, and what that person decided.

REVIEW and HOLD runs wait here, and so do REJECTs until someone marks the vendor email as sent. An Admin
resolves each item with a reason (at least 5 characters); anyone in the company can add a note, which leaves the
item open. Every action is stored in `resolutions`; nothing is deleted. Approvals made here add a ledger row, so duplicate checks and PO balances see them.

Accepting a suggested PO (assist.py) re-runs the PO and amount checks with that PO and approves only if
they all pass; the suggestion itself never decides anything.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import rules, store, teams
from .ai.assist import needs_po
from .config import Policy
from .parse import norm_po
from .rules import over_billing, usd

MIN_REASON = 5
NOTE = "note"      # anyone may add one, on any open item; it never closes the item

# What a person may do with each kind of decision, in the order the buttons appear.
ACTIONS = {
    "REVIEW": ["approve", "reject", "approve_partial", "accept_suggestion"],
    "HOLD": ["keep_hold", "release", "reject_fraud"],
    "REJECT": ["mark_email_sent"],
}
ACTION_LABELS = {
    "approve": "Approve", "reject": "Reject", "approve_partial": "Approve partial",
    "keep_hold": "Keep on hold", "release": "Release", "reject_fraud": "Reject as fraud",
    "mark_email_sent": "Mark email sent", "accept_suggestion": "Accept suggestion", NOTE: "Add note",
}
RELEASE_CONFIRMATION = ("I called the vendor on the number in the vendor master and confirmed the change")


def allowed_actions(result: dict) -> list[str]:
    """Approve partial only makes sense when the invoice over-bills its PO; accepting a suggested PO only when
    the missing PO is the one thing stopping the invoice."""
    actions = ACTIONS.get(result.get("decision"), [])
    actions = [a for a in actions if a != "approve_partial" or over_billing(result)]
    return [a for a in actions if a != "accept_suggestion" or needs_po(result)]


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
                      "headline": row["headline"], "started_at": row["started_at"], "file_hash": row["file_hash"],
                      "processed_by": row["actor_name"] or "", "result": result,
                      "actions": allowed_actions(result), "resolutions": store.resolutions(db, row["id"])})
    return items


def counts(items: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i["decision"]] = out.get(i["decision"], 0) + 1
    return out


def _chosen_po(db: Path, result: dict, po_number: str | None, policy: Policy) -> str:
    """The PO to approve against, after the PO and amount checks pass with it. Raises ValueError otherwise."""
    if not po_number:
        raise ValueError("Choose a PO to accept.")
    checks = rules.check_chosen_po(result.get("fields") or {}, {"vendor_id": result.get("vendor_id")},
                                   store.purchase_orders(db), po_number, policy)
    failed = [c["message"] for c in checks if c["action"]]
    if failed:
        raise ValueError("This PO doesn't pass the checks: " + " ".join(failed))
    return norm_po(po_number)


def _refuse_if_already_paid(db: Path, run_id: int, result: dict, policy: Policy) -> None:
    """Raise ValueError if another run already put this invoice in the ledger. Catches the same invoice
    processed twice before either run was resolved: approving the second would pay it twice. (A second
    submit for this same run is refused by the queue-status guard in resolve.)"""
    vendor = {"vendor_id": result["vendor_id"]} if result.get("vendor_id") else None
    others = [r for r in store.ledger(db) if r["source_run"] != run_id]
    checks = rules.check_duplicates(result.get("fields") or {}, vendor, others, [], policy)
    dup = next((c for c in checks if c["id"] == "dup" and c["action"] == "REJECT"), None)
    if dup:
        row = next(r for r in others if r["id"] == dup["data"]["ledger_id"])
        run = f" by run #{row['source_run']}" if row.get("source_run") else ""
        raise ValueError(f"This invoice is already in the ledger ({row['invoice_number'] or 'no number'}, "
                         f"{usd(row['total'])}, added{run}). Approving it again would pay it twice: reject it as "
                         "a duplicate instead.")


def _ledger_row(db: Path, run_id: int, result: dict, action: str, reason: str,
                po_number: str | None = None) -> tuple[dict | None, str]:
    """The ledger row an action adds (None if it adds none), and its status."""
    f = result.get("fields") or {}
    row = {"vendor_id": result.get("vendor_id"), "invoice_number": f.get("invoice_number"),
           "invoice_date": f.get("invoice_date"), "po_number": result.get("po_matched"), "subtotal": f.get("subtotal"),
           "tax": f.get("tax_total"), "total": f.get("total"), "source_run": run_id}
    if action == "approve":
        return {**row, "note": f"Approved by reviewer: {reason}"}, "Approved"
    if action == "release":
        return {**row, "note": f"Released on hold: {RELEASE_CONFIRMATION}. {reason}"}, "Approved"
    if action == "accept_suggestion":
        return {**row, "po_number": po_number, "note": f"Approved against suggested {po_number}: {reason}"}, "Approved"
    if action == "approve_partial":
        # Approve only what is left on the PO now; the excess stays unpaid until the vendor sorts it out.
        po = next((p for p in store.purchase_orders(db) if p["po_number"] == result.get("po_matched")), None)
        remaining = round(po["amount_ex_tax"] - po["invoiced_to_date"], 2) if po else 0
        subtotal = f.get("subtotal") or 0
        if remaining <= 0 or not subtotal:
            raise ValueError("Nothing is left on this PO to approve.")
        tax = round((f.get("tax_total") or 0) * remaining / subtotal, 2)  # sales tax in proportion to what is approved
        note = (f"Partial approval: {usd(remaining)} of {usd(subtotal)} approved; {usd(subtotal - remaining)} over the "
                f"PO held. Reviewer: {reason}")
        return {**row, "subtotal": remaining, "tax": tax, "total": round(remaining + tax, 2), "note": note}, \
            "Approved (partial)"
    return None, ""


def resolve(db: Path, run_id: int, action: str, reason: str | None, *, confirmed_call: bool = False,
            po_number: str | None = None, policy: Policy | None = None) -> dict:
    """Record a person's decision on a queued run. Raises ValueError (and changes nothing) if it isn't allowed.
    po_number is the suggested PO for accept_suggestion; policy gives the tolerance its amount check uses."""
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise ValueError(f"Give a reason of at least {MIN_REASON} characters.")
    row = _run(db, run_id)
    if row is None:
        raise ValueError(f"No such run: #{run_id}.")
    if row["queue_status"] != "open":
        raise ValueError("This item has already been resolved.")
    result = json.loads(row["result_json"])
    if action != NOTE:
        # approving, rejecting and releasing are the Admin's call (SPEC 17)
        teams.require_admin(db, "clear review items")
    if action != NOTE and action not in allowed_actions(result):
        raise ValueError(f"'{ACTION_LABELS.get(action, action)}' isn't available for a {row['decision']} item.")
    if action == "release" and not confirmed_call:
        # A changed bank account is the classic invoice fraud: only a call to the known number clears it.
        raise ValueError("Before releasing, confirm you called the vendor on the number in the vendor master.")
    if action == "accept_suggestion":
        po_number = _chosen_po(db, result, po_number, policy or Policy())
        reason = f"{po_number}: {reason}"   # the audit trail shows which PO was accepted

    ledger_row, status = _ledger_row(db, run_id, result, action, reason, po_number)
    if ledger_row:
        _refuse_if_already_paid(db, run_id, result, policy or Policy())
    resolution = {"run_id": run_id, "action": action, "reason": reason,
                  "amount": ledger_row["total"] if ledger_row else None,
                  "created_at": datetime.now().isoformat(timespec="seconds"), "actor_name": teams.who(db)}
    with store.conn(db) as c:  # one transaction: all of it happens, or none of it
        if action not in ("keep_hold", NOTE):
            # Only one resolution can close an item, even if the form is submitted twice at once.
            closed = c.execute("UPDATE runs SET queue_status='resolved' WHERE id=? AND queue_status='open'", (run_id,))
            if closed.rowcount == 0:
                raise ValueError("This item has already been resolved.")
        if ledger_row:
            store.insert_ledger_row(c, ledger_row, status)
        c.execute("INSERT INTO resolutions (run_id, action, reason, amount, created_at, actor_name) "
                  "VALUES (?,?,?,?,?,?)", (run_id, action, reason, resolution["amount"], resolution["created_at"],
                                           resolution["actor_name"]))
    return resolution
