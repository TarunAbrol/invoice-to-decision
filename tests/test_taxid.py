"""US identifiers on invoices: the supplier's EIN and the bank routing number."""
from __future__ import annotations

import pytest

from engine import taxid


@pytest.mark.parametrize("ein", ["94-1234567", "01-0000001", "99-9999999", "46-3021987"])
def test_an_ein_with_a_prefix_in_use_is_valid(ein):
    assert taxid.is_valid_ein(ein)


@pytest.mark.parametrize("ein", ["07-1234567", "00-1234567", "89-1234567", "941234567", "94-123456", "94-12345678",
                                 "AB-1234567", "", None])
def test_an_unused_prefix_or_the_wrong_shape_is_not_valid(ein):
    assert not taxid.is_valid_ein(ein)


def test_ocr_letters_in_digit_places_are_turned_back_into_digits():
    assert taxid.repair_ein("9O-l2S4B67") == ("90-1254867", True)
    assert taxid.repair_ein("94-1234567") == ("94-1234567", False)


def test_an_ein_is_found_next_to_its_label_and_repaired():
    text = "Litware, Inc.\nPhone (209) 555-0108\nFederal Tax ID (EIN): 46-3O21987\nInvoice # LIT-2026-0203"
    assert taxid.find_ein(text) == {"raw": "46-3O21987", "ein": "46-3021987", "repaired": True, "valid": True}


def test_a_phone_number_or_zip_is_never_read_as_an_ein():
    assert taxid.find_ein("Phone (209) 555-0108\nSan Francisco, CA 94129-1234\nAccount 3256896325") is None


@pytest.mark.parametrize("label", ["EIN:", "Tax ID", "TIN #", "FEIN"])
def test_the_usual_labels_are_recognised(label):
    assert taxid.find_ein(f"{label} 94-1234567")["ein"] == "94-1234567"


def test_a_routing_number_with_a_good_check_digit_is_valid():
    assert taxid.is_valid_routing("011000015")          # a real Federal Reserve routing number
    assert taxid.is_valid_routing("021000021")


@pytest.mark.parametrize("number", ["011000016", "12345678", "0110000150", "01100001A", "", None])
def test_a_wrong_check_digit_or_length_is_not_valid(number):
    assert not taxid.is_valid_routing(number)


def test_the_check_digit_completes_eight_digits():
    assert taxid.routing_check_digit("01100001") == "5"
    assert taxid.is_valid_routing("12100035" + taxid.routing_check_digit("12100035"))
