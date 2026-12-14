"""PO inference when no PO is printed (SPEC section 9, item 3)."""
from engine import rules, store
from engine.config import Policy

from conftest import golden


def test_sample_06_scores_both_open_pos(fresh_db):
    fields = golden("06_graphic_design_scanned_no_po.pdf")
    vendor = next(v for v in store.vendors(fresh_db) if v["vendor_id"] == "V005")
    po, checks, info = rules.match_po(fields, vendor, store.purchase_orders(fresh_db), Policy())
    scores = {c["po"]: round(c["score"], 2) for c in info["candidates"]}
    assert scores == {"PO-2026-0022": 1.00, "PO-2026-0013": 0.54}
    assert po["po_number"] == "PO-2026-0022"
