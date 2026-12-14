"""Normalisers that let the same invoice or PO written two ways compare equal (SPEC section 9, item 2)."""
from engine.extract import norm_invoice_no, norm_po, to_date


def test_invoice_number_written_two_ways_is_the_same():
    assert norm_invoice_no("LIT-2026-179") == norm_invoice_no("LIT/2026/0179")


def test_po_number_written_three_ways_is_the_same():
    assert norm_po("PO/2026/0015") == norm_po("po 2026-15") == "PO-2026-0015"


def test_dates_are_day_first():
    assert to_date("04/12/2026") == "2026-12-04"
