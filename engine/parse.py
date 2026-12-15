"""Small parsers shared by the readers: amounts, dates, and the normalised forms used to compare identifiers."""
from __future__ import annotations

import difflib
import re
from datetime import datetime

# Words that say what kind of company it is, not which one: "Contoso, Ltd." and "Contoso Ltd" are one supplier.
LEGAL_ENDINGS = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "plc",
                 "lp", "llp"}


def to_amount(s: str | None) -> float | None:
    if s is None:
        return None
    s = re.sub(r"^(?:US)?\$", "", s.replace(",", "").replace(" ", ""), flags=re.I)  # $3,100.00 and US$12.50
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def to_date(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip().replace(",", "")
    # US invoices are month-first: 12/04/2026 is 4 December 2026
    for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y", "%m/%d/%y", "%m-%d-%y", "%b %d %Y", "%B %d %Y", "%d %b %Y",
                "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def norm_invoice_no(s: str | None) -> str | None:
    """LIT-2026-179, LIT/2026/0179 and lit 2026 179 all become LIT|2026|179: letters exactly, numbers by value."""
    if not s:
        return None
    parts = re.findall(r"[A-Za-z]+|\d+", s.upper())
    return "|".join(str(int(p)) if p.isdigit() else p for p in parts) or None


def norm_po(s: str | None) -> str | None:
    """PO/2026/0015, PO 2026-15 and po-2026-0015 all become PO-2026-0015."""
    if not s:
        return None
    m = re.search(r"(20\d{2})\D{0,3}(\d{1,5})", s)
    if m and "PO" in s.upper():
        return f"PO-{m.group(1)}-{int(m.group(2)):04d}"
    return s.upper().strip()


def company_key(name: str | None) -> str:
    """A company name for comparing: lower case, no punctuation, no legal ending (Inc, Ltd, Corp...)."""
    words = re.findall(r"[a-z0-9]+", (name or "").lower().replace("&", " and "))
    while words and words[-1] in LEGAL_ENDINGS:
        words.pop()
    return " ".join(words)


def same_company(a: str | None, b: str | None) -> bool:
    """True when two names are the same company, allowing a misread letter or two (0.9 similar or more)."""
    ka, kb = company_key(a), company_key(b)
    return bool(ka and kb) and difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.9
