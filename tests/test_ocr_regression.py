"""Full regression with OCR, no AI (SPEC section 9, item 6): the rules reader's known results."""
from engine.pipeline import run

from conftest import EXPECTED, SAMPLES, TODAY, pdf, requires_tesseract


@requires_tesseract
def test_rules_reader_with_ocr_gives_known_decisions(fresh_db):
    for file in SAMPLES:
        r = run(pdf(file), file, db=fresh_db, today=TODAY)
        assert r["decision"] == EXPECTED[file]["expected_decision_rules_only"], file
