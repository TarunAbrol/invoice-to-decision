"""Live provider checks: real API calls, so each model is skipped unless its key is set.

Reads sample 01 (clean PDF) and sample 06 (scan, no PO printed) and compares the key fields with the
golden values. Run with:  pytest tests/live -v
"""
import pytest

from engine.ai import catalogue
from engine.ai.reader import read_with_ai
from engine.extract import fields_from_ai, norm_po
from engine.parse import same_company
from engine.reader import read_pdf

from conftest import golden, pdf

MODELS = catalogue.load_catalogue()
SAMPLES = ["01_litware_clean_po_match.pdf", "06_graphic_design_scanned_no_po.pdf"]


@pytest.mark.parametrize("spec", MODELS, ids=[m.id for m in MODELS])
@pytest.mark.parametrize("file", SAMPLES)
def test_model_reads_key_fields(spec, file):
    if not catalogue.is_available(spec):
        pytest.skip(f"{spec.label}: no API key (or no model id) configured")
    data = pdf(file)
    rd = read_pdf(data)
    got = fields_from_ai(read_with_ai(spec.id, data, rd.images, rd.text, fresh=True).fields)
    want = golden(file)
    for key in ("invoice_number", "vendor_tax_id", "invoice_date"):
        assert got[key] == want[key], f"{spec.id} {file}: {key}"
    assert same_company(got["bill_to"], want["bill_to"]), f"{spec.id} {file}: bill_to"
    assert norm_po(got["po_number"]) == norm_po(want["po_number"]), f"{spec.id} {file}: po_number"
    for key in ("subtotal", "total"):
        assert abs((got[key] or 0) - want[key]) <= 1, f"{spec.id} {file}: {key}"
