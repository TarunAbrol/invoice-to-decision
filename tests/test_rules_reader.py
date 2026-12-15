"""The rules reader on the seven core text samples (SPEC section 9, item 5)."""
import pytest

from engine.extract import extract, norm_po
from engine.reader import read_pdf

from conftest import GOLDEN, golden, pdf

CORE_TEXT = [f for f, g in GOLDEN.items() if g["set"] == "core" and not g["scanned"]]
EXACT = ["invoice_number", "invoice_date", "due_date", "vendor_tax_id", "bill_to", "bank_account", "routing_number",
         "tax_inclusive", "bank_change_notice"]
MONEY = ["subtotal", "tax_total", "total"]


def rules_fields(file):
    data = pdf(file)
    rd = read_pdf(data)
    fields, _meta = extract(rd.text, rd.images, data, model_id=None)
    return fields


def test_there_are_seven_core_text_samples():
    assert len(CORE_TEXT) == 7


@pytest.mark.parametrize("file", CORE_TEXT)
def test_rules_reader_matches_golden(file):
    got, want = rules_fields(file), golden(file)
    for k in EXACT:
        assert got[k] == want[k], f"{file}: {k}"
    for k in MONEY:
        assert abs(got[k] - want[k]) <= 0.05, f"{file}: {k}"   # to the cent, with rounding slack
    assert norm_po(got["po_number"]) == norm_po(want["po_number"]), file
    assert len(got["line_items"]) == len(want["line_items"]), file
