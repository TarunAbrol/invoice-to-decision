"""Stage 2: turn invoice text into structured fields.

Two readers:
  * rules  - regular expressions tuned to common Indian invoice layouts. Free, instant, offline.
  * llm    - Claude reads the text (and the page image for scanned invoices) and fills a
             fixed JSON schema through tool use. Handles layouts the rules have never seen.

When the LLM is on, we run both and compare the fields that drive the decision
(invoice number, PO, subtotal, total). If they disagree, the decision engine is told,
so a misread never silently becomes a payment.
"""
from __future__ import annotations

import base64
import io
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from . import gst
from .config import BUYER, GST_RATE

NUM = r"(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d{1,2})?"
DATE = r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}"


# ---------------- small parsers ----------------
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


def _trailing_numbers(line: str) -> tuple[str, list[float]]:
    toks = line.split()
    nums = []
    while toks and re.fullmatch(NUM, toks[-1].replace("Rs.", "")):
        nums.insert(0, to_amount(toks.pop()))
    return " ".join(toks), nums


# ---------------- rules reader ----------------
def extract_rules(text: str) -> dict:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    low = [l.lower() for l in lines]
    out = {
        "source": "rules", "vendor_name": None, "vendor_gstin": None, "vendor_gstin_repaired": False,
        "buyer_gstin": None, "invoice_number": None, "invoice_date": None, "due_date": None,
        "po_number": None, "line_items": [], "subtotal": None, "tax_lines": [], "tax_total": None,
        "total": None, "tax_inclusive": False, "bank_account": None, "ifsc": None,
        "bank_change_notice": False, "currency": "INR",
    }

    # vendor name: first line that is not a document title
    for l in lines[:4]:
        cand = re.sub(r"\b(TAX\s+)?INVOICE\b", "", l, flags=re.I).strip(" |-")
        if len(cand) >= 4 and not re.search(r"\d{3,}", cand):
            out["vendor_name"] = cand
            break

    # GSTINs: buyer is ours, vendor is the other one
    for g in gst.find_all(text):
        if g["gstin"] == BUYER["gstin"]:
            out["buyer_gstin"] = g["gstin"]
        elif out["vendor_gstin"] is None:
            out["vendor_gstin"], out["vendor_gstin_repaired"] = g["gstin"], g["repaired"]

    m = re.search(r"(?:invoice\s*(?:no\.?|#|number)|bill\s*no\.?)\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]+)", text, re.I)
    out["invoice_number"] = m.group(1).strip() if m else None

    m = re.search(rf"(?:invoice\s*date|dated|date\s*of\s*invoice)\s*[:\-]?\s*({DATE})", text, re.I)
    out["invoice_date"] = to_date(m.group(1)) if m else None
    m = re.search(rf"(?:due\s*date|payment\s*due\s*by|due\s*by)\s*[:\-]?\s*({DATE})", text, re.I)
    out["due_date"] = to_date(m.group(1)) if m else None

    m = re.search(r"(?:po\s*(?:no\.?|number|#)|customer\s*po|(?:your\s*)?order\s*ref(?:erence)?|purchase\s*order(?:\s*no\.?)?)"
                  r"\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]{3,})", text, re.I)
    if not m:
        m = re.search(r"\b(PO[-/ ]?20\d{2}[-/ ]?\d{3,4})\b", text, re.I)
    out["po_number"] = m.group(1).strip() if m else None

    # money lines
    in_particulars = False
    for l, lo in zip(lines, low):
        nums = re.findall(NUM, l)
        last = to_amount(nums[-1]) if nums else None
        rate_m = re.search(r"@\s*(\d+(?:\.\d+)?)\s*%|\((\d+(?:\.\d+)?)%\)", l)
        rate = float(rate_m.group(1) or rate_m.group(2)) / 100 if rate_m else None
        if re.match(r"^particulars\b", lo):
            in_particulars = True
            continue
        if re.match(r"^(sub\s*total|subtotal|taxable\s*value)\b", lo):
            out["subtotal"], in_particulars = last, False
        elif re.match(r"^(cgst|sgst|igst|utgst)\b", lo):
            out["tax_lines"].append({"type": lo[:4].upper().strip(), "rate": rate, "amount": last})
        elif re.match(r"^total\s*\(?\s*inclusive", lo) or "inclusive of gst" in lo and lo.startswith("total"):
            out["total"], out["tax_inclusive"] = last, True
        elif re.match(r"^(grand\s*total|amount\s*payable|total)\b", lo) and out["total"] is None:
            out["total"] = last
        else:
            desc, tnums = _trailing_numbers(l)
            if len(tnums) >= 3 and tnums[-1] and abs(tnums[-3] * tnums[-2] - tnums[-1]) <= 1:
                d = re.sub(r"^\d+\s+", "", desc)  # drop the row number; an HSN code, if any, was in tnums
                out["line_items"].append({"description": d, "quantity": tnums[-3],
                                          "unit_price": tnums[-2], "amount": tnums[-1]})
            elif in_particulars and len(tnums) == 1 and "." in l.split()[-1]:
                out["line_items"].append({"description": desc, "quantity": 1,
                                          "unit_price": tnums[0], "amount": tnums[0]})

    if out["tax_lines"]:
        out["tax_total"] = round(sum(t["amount"] or 0 for t in out["tax_lines"]), 2)

    m = re.search(r"(?:a/?c\s*no\.?|account\s*no\.?|a/c)\s*[:\-]?\s*([0-9]{9,18})", text, re.I)
    out["bank_account"] = m.group(1) if m else None
    m = re.search(r"\b([A-Z]{4}[0O][A-Z0-9]{6})\b", text)
    if m:
        out["ifsc"] = m.group(1)[:4] + "0" + m.group(1)[5:]
    out["bank_change_notice"] = bool(re.search(
        r"(new|changed|updated|revised)\s+(bank|account)|bank\s+(details|account)\s+(have|has)\s+changed", text, re.I))
    return out


# ---------------- LLM reader ----------------
SCHEMA = {
    "type": "object",
    "properties": {
        "vendor_name": {"type": ["string", "null"]},
        "vendor_gstin": {"type": ["string", "null"], "description": "Seller's 15-character GSTIN"},
        "buyer_gstin": {"type": ["string", "null"], "description": "GSTIN of the billed-to party"},
        "invoice_number": {"type": ["string", "null"], "description": "Exactly as printed"},
        "invoice_date": {"type": ["string", "null"], "description": "YYYY-MM-DD; Indian invoices are day-first"},
        "due_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
        "po_number": {"type": ["string", "null"], "description": "Purchase order reference exactly as printed, or null if absent. Never invent one."},
        "line_items": {"type": "array", "items": {"type": "object", "properties": {
            "description": {"type": "string"}, "quantity": {"type": ["number", "null"]},
            "unit_price": {"type": ["number", "null"]}, "amount": {"type": ["number", "null"]}}}},
        "subtotal": {"type": ["number", "null"], "description": "Taxable value before GST. Null if only an inclusive total is printed."},
        "tax_lines": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": ["CGST", "SGST", "IGST", "UTGST", "OTHER"]},
            "rate": {"type": ["number", "null"], "description": "As a fraction, e.g. 0.09"},
            "amount": {"type": ["number", "null"]}}}},
        "total": {"type": ["number", "null"], "description": "Final amount payable"},
        "tax_inclusive": {"type": "boolean", "description": "True if GST is included in the total and not shown separately"},
        "bank_account": {"type": ["string", "null"]},
        "ifsc": {"type": ["string", "null"]},
        "bank_change_notice": {"type": "boolean", "description": "True if the invoice says bank details are new or changed"},
    },
    "required": ["invoice_number", "total", "tax_inclusive", "bank_change_notice", "line_items", "tax_lines"],
}

PROMPT = """You are reading a vendor invoice for an accounts-payable team in India.
Fill the record_invoice tool exactly from what is printed. Rules:
- Copy identifiers (invoice number, PO, GSTIN, account number, IFSC) character for character.
- If a field is not printed, return null. Never guess or compute a PO number.
- Amounts are plain numbers in rupees (no commas, no currency symbol).
- Dates are day-first in India: 04/12/2026 is 4 December 2026.
Invoice text (may contain OCR errors):
-----
{text}
-----"""


def extract_llm(text: str, images: list[bytes], model: str) -> dict:
    import anthropic  # imported lazily so the app runs without it

    content = []
    for png in images[:2]:  # scanned pages: let the model look at the page as well as the OCR text
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(png))
            im.thumbnail((1600, 1600))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            png = buf.getvalue()
        except Exception:
            pass
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                     "data": base64.b64encode(png).decode()}})
    content.append({"type": "text", "text": PROMPT.format(text=text[:12000])})
    client = anthropic.Anthropic()
    resp = client.messages.create(
        model=model, max_tokens=2000,
        tools=[{"name": "record_invoice", "description": "Record the fields of one invoice.", "input_schema": SCHEMA}],
        tool_choice={"type": "tool", "name": "record_invoice"},
        messages=[{"role": "user", "content": content}],
    )
    data = next(b.input for b in resp.content if getattr(b, "type", "") == "tool_use")
    out = extract_rules("")  # same shape, all empty
    out.update({k: v for k, v in data.items() if k in out})
    out["source"] = "llm"
    if out.get("vendor_gstin"):
        out["vendor_gstin"], out["vendor_gstin_repaired"] = gst.repair(out["vendor_gstin"])
    out["invoice_date"] = to_date(out.get("invoice_date")) or out.get("invoice_date")
    out["due_date"] = to_date(out.get("due_date")) or out.get("due_date")
    if out["tax_lines"]:
        out["tax_total"] = round(sum((t.get("amount") or 0) for t in out["tax_lines"]), 2)
    return out


# ---------------- combine ----------------
@dataclass
class CrossCheck:
    """How the AI reader's fields compare with the rules reader's on the fields that drive the decision."""
    disagreements: list[str] = field(default_factory=list)  # both read a value and they differ: "PO: X vs Y"
    unconfirmed: list[str] = field(default_factory=list)    # only one reader found a value: "PO"
    skipped: bool = False                                   # the rules reader had no text, so only one reader ran


def compare(ai: dict, rules: dict) -> CrossCheck:
    """Compare the decision-driving fields. A value only one reader found is unconfirmed, not a disagreement."""
    cross = CrossCheck()
    pairs = [("invoice number", "invoice_number", norm_invoice_no), ("PO", "po_number", norm_po),
             ("subtotal", "subtotal", None), ("total", "total", None)]
    for label, key, norm in pairs:
        x, y = ai.get(key), rules.get(key)
        if x in (None, "") and y in (None, ""):
            continue
        if x in (None, "") or y in (None, ""):
            cross.unconfirmed.append(label)
        elif norm and norm(x) != norm(y):
            cross.disagreements.append(f"{label}: {x} vs {y}")
        elif not norm and abs(x - y) > 1:  # amounts: allow a rupee of rounding
            cross.disagreements.append(f"{label}: {x:,.2f} vs {y:,.2f}")
    return cross


def extract(text: str, images: list[bytes], use_llm: bool, model: str) -> tuple[dict, dict]:
    """Returns (fields, meta). meta tells the UI which reader was used and where readers disagreed."""
    rules = extract_rules(text)
    meta = {"reader": "rules", "cross_check": None, "llm_error": None}
    fields = rules
    if use_llm:
        try:
            llm = extract_llm(text, images, model)
            fields = llm
            meta["reader"] = f"llm ({model}) + rules cross-check"
            cross = compare(llm, rules) if text.strip() else CrossCheck(skipped=True)
            meta["cross_check"] = asdict(cross)
        except Exception as e:  # network, quota, bad key: degrade to rules, never crash a run
            meta["llm_error"] = f"{type(e).__name__}: {e}"[:300]
            meta["reader"] = "rules (LLM failed, fell back)"

    # Tax-inclusive totals: back-calculate the taxable value.
    if fields.get("tax_inclusive") and fields.get("total") and not fields.get("subtotal"):
        fields["subtotal"] = round(fields["total"] / (1 + GST_RATE), 2)
        fields["tax_total"] = round(fields["total"] - fields["subtotal"], 2)
        meta["back_calculated_tax"] = True
    return fields, meta
