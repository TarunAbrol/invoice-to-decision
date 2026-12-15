"""Golden pipeline test (SPEC section 9, item 4).

Inject the printed values of each sample (bypassing both readers), process 01 -> 14 in order on a fresh
database, and check the decision engine gives exactly the labelled result. This pins the decision rules:
any change that alters a decision on a sample fails here.
"""
from engine.pipeline import run

from conftest import EXPECTED, SAMPLES, TODAY, golden, pdf


def flagged(checks):
    """Checks that set an action or were info/warn, as (id, outcome, action) triples."""
    return {(c["id"], c["outcome"], c["action"]) for c in checks if c["action"] or c["outcome"] in ("info", "warn")}


def test_samples_01_to_14_give_labelled_results(fresh_db):
    for file in SAMPLES:
        exp = EXPECTED[file]
        r = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override=golden(file))
        assert r["decision"] == exp["expected_decision"], file
        assert r["po_matched"] == exp["po_matched"], file
        assert (r["po_info"] or {}).get("method") == exp["po_method"], file
        want = {(c["id"], c["outcome"], c["action"]) for c in exp["flagged_checks"]}
        got = {t for t in flagged(r["checks"]) if t[0] not in exp["optional_check_ids"]}
        assert got == want, file
        low, high = exp["confidence_range"]
        assert low - 0.005 <= r["confidence"] <= high + 0.005, file


def test_missing_subtotal_goes_to_review_without_crashing(fresh_db):
    # Regression: _explain once crashed looking for over-billing data when no subtotal was read.
    fields = golden("01_litware_clean_po_match.pdf")
    fields.update(subtotal=None, tax_total=None)
    r = run(pdf("01_litware_clean_po_match.pdf"), "01.pdf", db=fresh_db, today=TODAY, fields_override=fields)
    assert r["decision"] == "REVIEW"
    amount = next(c for c in r["checks"] if c["id"] == "amount")
    assert "over_by" not in amount["data"]
    assert "Options for the AP lead" not in r["next_action"]
