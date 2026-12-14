"""GSTIN checksum and OCR repair (SPEC section 9, item 1)."""
import csv

from engine import gst
from engine.config import BUYER, DATA


def test_known_valid_gstin():
    assert gst.is_valid("27AAPFU0939F1ZV")


def test_wrong_check_character_is_invalid():
    assert not gst.is_valid("27AAPFU0939F1ZA")


def test_every_gstin_in_seed_data_is_valid():
    with open(DATA / "vendors.csv", newline="") as f:
        gstins = [row["gstin"] for row in csv.DictReader(f)] + [BUYER["gstin"]]
    assert gstins and all(gst.is_valid(g) for g in gstins)


def test_repair_fixes_letter_o_read_for_zero():
    assert gst.repair("O6AAEFD3318E1ZY") == ("06AAEFD3318E1ZY", True)


def test_repair_uses_checksum_when_b_was_really_a_six():
    # Tesseract 5.4 reads the "06" of sample 12's GSTIN as "OB". B is usually an 8, but only 6 passes the checksum.
    assert gst.repair("OBAAEFD3318E1ZY") == ("06AAEFD3318E1ZY", True)


def test_repair_keeps_first_reading_when_no_candidate_is_valid():
    fixed, changed = gst.repair("OBAAEFD3318E1ZA")
    assert fixed == "08AAEFD3318E1ZA" and changed
