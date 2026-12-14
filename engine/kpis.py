"""Dashboard figures for one workspace: what was processed, what it was worth, what the AI cost, and an
estimate of the time saved. Everything is computed from the runs and the work-queue actions, so the numbers
always match the audit trail.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import store

MINUTES_PER_INVOICE = 6        # assumption: a person's time to check and key in one routine invoice
APPROVING_ACTIONS = ("approve", "release", "approve_partial", "accept_suggestion")


def _is_duplicate(result: dict) -> bool:
    """Rejected because it was already in the ledger: a payment the duplicate check prevented."""
    return any(c["id"] == "dup" and c["action"] == "REJECT" for c in result.get("checks", []))


def workspace_kpis(db: Path, minutes_per_invoice: float = MINUTES_PER_INVOICE) -> dict:
    runs = [{**r, "result": json.loads(r["result_json"] or "{}")}
            for r in store.q(db, "SELECT id, decision, total, queue_status, result_json FROM runs "
                                 "WHERE decision IS NOT NULL")]
    actions = store.resolutions(db)
    released = {a["run_id"] for a in actions if a["action"] == "release"}
    auto = [r for r in runs if r["decision"] == "APPROVE"]
    return {
        "processed": len(runs),
        "auto_approved": len(auto),
        "auto_approved_pct": len(auto) / len(runs) if runs else None,
        "open_in_queue": sum(r["queue_status"] == "open" for r in runs),
        # approved by the rules, plus what people approved in the work queue (partial approvals at their amount)
        "approved_value": sum(r["total"] or 0 for r in auto)
                          + sum(a["amount"] or 0 for a in actions if a["action"] in APPROVING_ACTIONS),
        "blocked_by_hold": sum(r["total"] or 0 for r in runs if r["decision"] == "HOLD" and r["id"] not in released),
        "duplicates_prevented": sum(r["total"] or 0 for r in runs if _is_duplicate(r["result"])),
        "ai_spend_usd": sum((r["result"].get("ai") or {}).get("cost_usd") or 0 for r in runs),
        "hours_saved": len(auto) * minutes_per_invoice / 60,
    }
