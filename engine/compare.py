"""Compare mode: run the same invoice through several readers and show where they differ.

Each reader runs in its own temporary workspace, starting from fresh demo data, so a comparison never
changes the visitor's ledger or queue (and the second run isn't flagged as a duplicate of the first).
Cached AI reads are used unless `fresh` is set.
"""
from __future__ import annotations

from datetime import date

from . import workspace
from .ai import catalogue
from .config import Policy
from .parse import norm_invoice_no, norm_po
from .pipeline import run

MAX_AI_MODELS = 3
RULES_LABEL = "Rules + OCR"

# (field key, label used in the table and in "Models disagree on: ...")
COMPARE_FIELDS = [("vendor_tax_id", "vendor EIN"), ("invoice_number", "invoice number"),
                  ("invoice_date", "invoice date"), ("po_number", "PO"), ("subtotal", "subtotal"),
                  ("tax_total", "sales tax"), ("total", "total"), ("bank_account", "bank account"),
                  ("routing_number", "routing number")]
AMOUNT_FIELDS = {"subtotal", "tax_total", "total"}
AMOUNT_SLACK = 0.05  # dollars: cents rounding is not a disagreement


def _label(model_id: str | None) -> str:
    if model_id is None:
        return RULES_LABEL
    spec = catalogue.get_spec(model_id)
    return spec.label if spec else model_id


def compare_runs(pdf_bytes: bytes, file_name: str, model_ids: list[str | None], *, fresh: bool = False,
                 policy: Policy | None = None, today: date | None = None, on_progress=None) -> list[dict]:
    """One column per reader (None = rules + OCR): decision, confidence, time, tokens, cost and fields."""
    model_ids = list(dict.fromkeys(model_ids))
    ai_count = sum(m is not None for m in model_ids)
    if len(model_ids) < 2 or ai_count > MAX_AI_MODELS:
        raise ValueError("Pick at least two readers to compare: up to 3 AI models, plus the rules reader if you like.")
    columns = []
    for n, model_id in enumerate(model_ids):
        if on_progress:
            on_progress(n, len(model_ids), _label(model_id))
        with workspace.temp_workspace() as db:
            r = run(pdf_bytes, file_name, policy, db=db, model_id=model_id, fresh=fresh, today=today)
        ai = r.get("ai") or {}
        columns.append({
            "model_id": model_id, "label": _label(model_id), "decision": r["decision"],
            "confidence": r["confidence"], "seconds": r["duration_ms"] / 1000, "headline": r["headline"],
            "input_tokens": ai.get("input_tokens"), "output_tokens": ai.get("output_tokens"),
            "cost_usd": ai.get("cost_usd"), "cached": ai.get("cached"), "notice": r.get("ai_notice"),
            "fields": r["fields"], "po_matched": r.get("po_matched"),
        })
    return columns


def _same(key: str, a, b) -> bool:
    """Do two readers agree on this field? Missing on both sides counts as agreeing."""
    if a is None or b is None:
        return a is None and b is None
    if key in AMOUNT_FIELDS:
        return abs(float(a) - float(b)) <= AMOUNT_SLACK
    if key == "invoice_number":
        return norm_invoice_no(a) == norm_invoice_no(b)
    if key == "po_number":
        return norm_po(a) == norm_po(b)
    return str(a).strip().upper() == str(b).strip().upper()


def field_rows(columns: list[dict]) -> list[dict]:
    """The fields table, one row per field and one value per reader.

    A value is in the majority when more than half the readers (itself included) agree with it; every
    other cell `differs` and is highlighted. So with two readers that disagree, both are highlighted.
    """
    rows = []
    for key, label in COMPARE_FIELDS:
        values = [c["fields"].get(key) for c in columns]
        agreeing = [sum(_same(key, v, other) for other in values) for v in values]
        differs = [n * 2 <= len(values) for n in agreeing]
        rows.append({"key": key, "label": label, "values": values, "differs": differs})
    return rows


def disagreements(rows: list[dict]) -> list[str]:
    return [r["label"] for r in rows if any(r["differs"])]


def agreement_line(rows: list[dict]) -> str:
    fields = disagreements(rows)
    return f"Models disagree on: {', '.join(fields)}" if fields else "All models agree"
