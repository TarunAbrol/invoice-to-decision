"""Cross-check between the AI reader and the rules reader (SPEC section 3)."""
from engine.extract import CrossCheck, compare
from engine.pipeline import consensus_check


def fields(**kw):
    base = {"invoice_number": "ADC-2026-0004", "po_number": "PO-2026-1822", "subtotal": 1995.0, "total": 2294.25}
    base.update(kw)
    return base


def test_values_written_differently_but_meaning_the_same_agree():
    cross = compare(fields(), fields(invoice_number="ADC/2026/4", po_number="PO/2026/1822", total=2294.29))   # within 5 cents
    assert cross.disagreements == [] and cross.unconfirmed == []


def test_both_readers_have_different_values_is_a_disagreement():
    cross = compare(fields(), fields(invoice_number="ADC-2026-0005", subtotal=1895.0))
    assert [d.split(":")[0] for d in cross.disagreements] == ["invoice number", "subtotal"]
    assert cross.unconfirmed == []


def test_one_reader_found_nothing_is_unconfirmed_not_a_disagreement():
    cross = compare(fields(), fields(po_number=None, total=None))
    assert cross.disagreements == []
    assert cross.unconfirmed == ["PO", "total"]


def test_disagreement_sends_to_review_and_cuts_confidence():
    check, factor = consensus_check(CrossCheck(disagreements=["total: 1.00 vs 2.00"]))
    assert (check["id"], check["outcome"], check["action"]) == ("consensus", "fail", "REVIEW")
    assert factor == 0.6


def test_unconfirmed_is_information_only():
    check, factor = consensus_check(CrossCheck(unconfirmed=["PO"]))
    assert (check["id"], check["outcome"], check["action"]) == ("consensus", "info", None)
    assert check["message"] == "Rules reader could not confirm: PO."
    assert factor == 0.9


def test_full_agreement_passes():
    check, factor = consensus_check(CrossCheck())
    assert (check["outcome"], check["action"], factor) == ("pass", None, 1.0)


def test_no_rules_text_skips_the_cross_check():
    check, factor = consensus_check(CrossCheck(skipped=True))
    assert check is None and factor == 1.0
