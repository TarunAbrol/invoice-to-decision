"""US identifiers on invoices: the supplier's EIN and the bank's ABA routing number.

An EIN (employer identification number) is two digits, a hyphen and seven digits: 94-1234567. The first two are
the IRS prefix, and some prefixes are never issued, so a typo or an invented EIN often shows there. Every place
holds a digit, so letters OCR put there (O for 0, S for 5) can be turned back into digits.

A routing number is nine digits whose last one is a check digit: 3, 7 and 1 times the digits, in turn, add up to
a multiple of 10. A mistyped routing number almost always fails it.
"""
from __future__ import annotations

import re

# IRS prefixes never issued: an EIN starting with one of these is a typo, a misread or made up.
UNUSED_PREFIXES = {"00", "07", "08", "09", "17", "18", "19", "28", "29", "49", "69", "70", "78", "79", "89", "96", "97"}
TO_DIGIT = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2"})

# An EIN next to its label: "EIN: 94-1234567", "Federal Tax ID (EIN) 94-1234567", "TIN # 94 - 1234567".
LABELLED_EIN = re.compile(r"\b(?:F?EIN|TIN|Tax\s*ID)\b[^\n0-9OILSBZ]{0,12}([0-9OILSBZ]{2}\s?-\s?[0-9OILSBZ]{7})\b",
                          re.I)


def is_valid_ein(ein: str | None) -> bool:
    return bool(ein) and re.fullmatch(r"\d{2}-\d{7}", ein) is not None and ein[:2] not in UNUSED_PREFIXES


def repair_ein(raw: str) -> tuple[str, bool]:
    """Undo OCR's letters-for-digits and tidy the spacing. Returns (ein, was_changed)."""
    tidy = re.sub(r"\s", "", raw.upper())
    fixed = tidy.translate(TO_DIGIT)
    return fixed, fixed != tidy


def find_ein(text: str) -> dict | None:
    """The first labelled EIN in the text, repaired and checked."""
    m = LABELLED_EIN.search(text or "")
    if not m:
        return None
    ein, repaired = repair_ein(m.group(1))
    return {"raw": m.group(1), "ein": ein, "repaired": repaired, "valid": is_valid_ein(ein)}


def routing_check_digit(first8: str) -> str:
    weights = (3, 7, 1, 3, 7, 1, 3, 7)
    total = sum(int(d) * w for d, w in zip(first8, weights))
    return str((10 - total % 10) % 10)


def is_valid_routing(number: str | None) -> bool:
    return bool(number) and re.fullmatch(r"\d{9}", number) is not None and routing_check_digit(number[:8]) == number[8]
