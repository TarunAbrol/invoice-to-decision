"""Small parsers shared by the readers: amounts, dates, and the normalised forms used to compare identifiers."""
from __future__ import annotations

import re
from datetime import datetime


def to_amount(s: str | None) -> float | None:
    if s is None:
        return None
    s = s.replace(",", "").replace(" ", "")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def to_date(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip().replace(",", "")
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%y", "%d/%m/%y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def norm_invoice_no(s: str | None) -> str | None:
    """APX/42, APX-0042 and apx 042 all become APX|42: compare letters exactly and numbers by value."""
    if not s:
        return None
    parts = re.findall(r"[A-Za-z]+|\d+", s.upper())
    return "|".join(str(int(p)) if p.isdigit() else p for p in parts) or None


def norm_po(s: str | None) -> str | None:
    """PO/2026/0155, PO 2026-155 and po-2026-0155 all become PO-2026-0155."""
    if not s:
        return None
    m = re.search(r"(20\d{2})\D{0,3}(\d{1,5})", s)
    if m and "PO" in s.upper():
        return f"PO-{m.group(1)}-{int(m.group(2)):04d}"
    return s.upper().strip()
