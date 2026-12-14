"""GSTIN helpers: format, checksum, OCR repair, and which GST type applies.

A GSTIN is 15 characters: 2-digit state code, 10-character PAN, entity number,
the letter Z, and a check character computed from the first 14.
Because the structure is fixed, we can undo common OCR confusions (O/0, I/1, S/5, B/8)
position by position and then confirm the result with the checksum.
"""
from __future__ import annotations

import itertools
import re

CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_RE = re.compile(r"\b[0-9OILSB]{2}[A-Z0-9]{5}[0-9OILSB]{4}[A-Z0-9][0-9A-Z][Z2][0-9A-Z]\b")

# What OCR may have meant by a character, by what the slot must hold. The first option is the most likely;
# later options are tried only when the first reading fails the checksum (e.g. some OCR builds read 6 as B).
TO_DIGIT = {"O": "0", "I": "1", "L": "1", "S": "5", "B": "86", "Z": "2"}
TO_LETTER = {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z"}


def checksum_char(first14: str) -> str:
    factor, total = 1, 0
    for ch in first14:
        p = CHARS.index(ch) * factor
        factor = 2 if factor == 1 else 1
        total += p // 36 + p % 36
    return CHARS[(36 - total % 36) % 36]


def is_valid(gstin: str | None) -> bool:
    if not gstin or len(gstin) != 15 or not re.fullmatch(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]", gstin):
        return False
    return checksum_char(gstin[:14]) == gstin[14]


def repair(raw: str) -> tuple[str, bool]:
    """Fix OCR confusions using the fixed GSTIN structure. Returns (gstin, was_changed).

    Each slot gets its possible readings. The most likely reading wins, unless it fails the checksum and
    exactly one other combination passes it: then the checksum has told us which reading was right.
    """
    g = raw.upper().replace(" ", "")
    if len(g) != 15:
        return g, False
    options = []
    for i, c in enumerate(g):
        if i in (0, 1) or 7 <= i <= 10:          # digits
            options.append(TO_DIGIT.get(c, c))
        elif 2 <= i <= 6 or i == 11:             # letters
            options.append(TO_LETTER.get(c, c))
        elif i == 13:
            options.append("Z")
        else:
            options.append(c)
    candidates = ["".join(combo) for combo in itertools.product(*options)]
    valid = [c for c in candidates if is_valid(c)]
    fixed = valid[0] if len(valid) == 1 else candidates[0]
    return fixed, fixed != g


def find_all(text: str) -> list[dict]:
    """Every GSTIN-looking string in the text, repaired and checked."""
    out, seen = [], set()
    for m in GSTIN_RE.finditer(text.upper()):
        fixed, changed = repair(m.group(0))
        if fixed in seen:
            continue
        seen.add(fixed)
        out.append({"raw": m.group(0), "gstin": fixed, "repaired": changed, "valid": is_valid(fixed)})
    return out


def state_code(gstin: str | None) -> str | None:
    return gstin[:2] if gstin and len(gstin) >= 2 else None
