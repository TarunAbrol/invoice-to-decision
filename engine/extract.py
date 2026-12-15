"""Stage 2: turn invoice text into structured fields.

Two readers:
  * rules - regular expressions tuned to common US invoice layouts. Free, instant, offline.
  * AI    - any model from config/models.toml reads the PDF (or its page images, or its text) and fills
            one fixed schema. Handles layouts the rules have never seen. See engine/ai/.

When an AI model is selected we run both and compare the fields that drive the decision (invoice number,
PO, subtotal, total). If they disagree, the decision engine is told, so a misread never silently becomes a
payment. The AI only reads: it never makes or changes a decision.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from . import taxid
from .ai import catalogue
from .ai.base import AILimitError, AIQuotaError, AIReadResult
from .ai.reader import read_with_ai
from .ai.schema import InvoiceFields
from .config import BUYER, TAX_RATE
from .parse import company_key, norm_invoice_no, norm_po, to_amount, to_date  # noqa: F401 (re-exported)

NUM = r"(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d{1,2})?"
DATE = r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}"


def _trailing_numbers(line: str) -> tuple[str, list[float]]:
    toks = line.split()
    nums = []
    while toks and re.fullmatch(NUM, toks[-1].replace("$", "")):
        nums.insert(0, to_amount(toks.pop()))
    return " ".join(toks), nums


# ---------------- rules reader ----------------
def extract_rules(text: str, company: dict = BUYER) -> dict:
    """Read the fields with patterns. company is who the invoices should be billed to (its name)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    low = [l.lower() for l in lines]
    out = {
        "source": "rules", "vendor_name": None, "vendor_tax_id": None, "vendor_tax_id_repaired": False,
        "bill_to": None, "invoice_number": None, "invoice_date": None, "due_date": None,
        "po_number": None, "line_items": [], "subtotal": None, "tax_lines": [], "tax_total": None,
        "total": None, "tax_inclusive": False, "bank_account": None, "routing_number": None,
        "bank_change_notice": False, "currency": "USD",
    }

    # vendor name: first line that is not a document title
    for l in lines[:4]:
        cand = re.sub(r"\b(TAX\s+)?INVOICE\b", "", l, flags=re.I).strip(" |-")
        if len(cand) >= 4 and not re.search(r"\d{3,}", cand):
            out["vendor_name"] = cand
            break

    ein = taxid.find_ein(text)
    if ein:
        out["vendor_tax_id"], out["vendor_tax_id_repaired"] = ein["ein"], ein["repaired"]

    # billed to: our own name anywhere on the invoice; else whatever follows the Bill To label
    ours = company_key(company.get("name"))
    if ours and f" {ours} " in f" {company_key(text)} ":
        out["bill_to"] = company["name"]
    else:
        for i, l in enumerate(lines):
            m = re.match(r"(?:bill(?:ed)?|sold)\s*to\s*[:\-]?\s*(.*)", l, re.I)
            if m:
                out["bill_to"] = m.group(1).strip() or (lines[i + 1] if i + 1 < len(lines) else None)
                break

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
        elif re.match(r"^(sales\s*tax|tax)\b(?!\s*id)", lo):
            out["tax_lines"].append({"type": "Sales tax", "rate": rate, "amount": last})
        elif re.match(r"^total\s*\(?\s*(tax\s*included|incl)", lo):
            out["total"], out["tax_inclusive"] = last, True
        elif re.match(r"^(grand\s*total|amount\s*due|balance\s*due|amount\s*payable|total)\b", lo) and out["total"] is None:
            out["total"] = last
        else:
            desc, tnums = _trailing_numbers(l)
            if len(tnums) >= 3 and tnums[-1] and abs(tnums[-3] * tnums[-2] - tnums[-1]) <= 1:
                d = re.sub(r"^\d+\s+", "", desc)  # drop the row number
                out["line_items"].append({"description": d, "quantity": tnums[-3],
                                          "unit_price": tnums[-2], "amount": tnums[-1]})
            elif in_particulars and len(tnums) == 1 and "." in l.split()[-1]:
                out["line_items"].append({"description": desc, "quantity": 1,
                                          "unit_price": tnums[0], "amount": tnums[0]})

    if out["tax_lines"]:
        out["tax_total"] = round(sum(t["amount"] or 0 for t in out["tax_lines"]), 2)

    m = re.search(r"(?:account\s*(?:no\.?|number|#)|acct\.?\s*(?:no\.?|#)?|a/c)\s*[:\-]?\s*([0-9]{6,17})", text, re.I)
    out["bank_account"] = m.group(1) if m else None
    m = re.search(r"(?:routing|aba|rtn)\s*(?:no\.?|number|#)?\s*[:\-]?\s*([0-9]{9})\b", text, re.I)
    out["routing_number"] = m.group(1) if m else None
    out["bank_change_notice"] = bool(re.search(
        r"(new|changed|updated|revised)\s+(bank|account)|bank\s+(details|account)\s+(have|has)\s+changed", text, re.I))
    return out


# ---------------- AI reader ----------------
def fields_from_ai(ai: InvoiceFields) -> dict:
    """The AI's record in the engine's field-dict shape (the same keys the rules reader fills)."""
    out = extract_rules("")  # same shape, all empty
    out.update(ai.model_dump())
    out["source"] = "ai"
    # The schema lets the AI leave a line's description or a tax line's type empty; the rules expect text.
    for item in out["line_items"]:
        item["description"] = item.get("description") or ""
    for tax in out["tax_lines"]:
        tax["type"] = tax.get("type") or "Sales tax"
    if out["vendor_tax_id"]:
        out["vendor_tax_id"], out["vendor_tax_id_repaired"] = taxid.repair_ein(out["vendor_tax_id"])
    if out["tax_lines"]:
        out["tax_total"] = round(sum((t.get("amount") or 0) for t in out["tax_lines"]), 2)
    return out


def describe_ai_read(result: AIReadResult, label: str) -> dict:
    """What the run detail and dashboard show about the AI read: model, input, tokens, cost, time."""
    spec = catalogue.get_spec(result.model_id)
    cost = 0.0 if result.cached or spec is None else catalogue.cost_usd(result.usage, spec)  # cached reads are free
    return {"model_id": result.model_id, "label": label, "input_mode": result.input_mode,
            "input_tokens": result.usage.input_tokens, "output_tokens": result.usage.output_tokens,
            "cost_usd": round(cost, 6), "latency_ms": 0 if result.cached else result.latency_ms,
            "cached": result.cached, "created_at": result.created_at}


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
        elif not norm and abs(x - y) > 0.05:  # amounts: allow a few cents of rounding
            cross.disagreements.append(f"{label}: {x:,.2f} vs {y:,.2f}")
    return cross


def extract(text: str, images: list[bytes], pdf_bytes: bytes, model_id: str | None = None,
            fresh: bool = False, company: dict = BUYER) -> tuple[dict, dict]:
    """Returns (fields, meta). meta says which reader was used, how the readers compared, and any AI notice."""
    rules = extract_rules(text, company)
    meta = {"reader": "rules", "cross_check": None, "ai": None, "ai_notice": None}
    fields = rules
    if model_id:
        spec = catalogue.get_spec(model_id)
        label = spec.label if spec else model_id
        try:
            result = read_with_ai(model_id, pdf_bytes, images, text, fresh=fresh)
            fields = fields_from_ai(result.fields)
            meta["ai"] = describe_ai_read(result, label)
            meta["reader"] = f"AI ({label}) + rules cross-check"
            cross = compare(fields, rules) if text.strip() else CrossCheck(skipped=True)
            meta["cross_check"] = asdict(cross)
        except AIQuotaError:
            meta["ai_notice"] = f"{label} is busy or out of today's free quota. Used the rules reader; try another model."
        except AILimitError:
            meta["ai_notice"] = "Daily AI limit reached; used the rules reader."
        except Exception as e:  # network, bad key, invalid output: degrade to rules, never crash a run
            meta["ai_notice"] = f"{label} could not read this invoice ({type(e).__name__}: {e})"[:300] + \
                                ". Used the rules reader."
        if meta["ai_notice"]:
            meta["reader"] = "rules (AI unavailable, fell back)"

    # Tax-inclusive totals: back-calculate the taxable value.
    if fields.get("tax_inclusive") and fields.get("total") and not fields.get("subtotal"):
        fields["subtotal"] = round(fields["total"] / (1 + TAX_RATE), 2)
        fields["tax_total"] = round(fields["total"] - fields["subtotal"], 2)
        meta["back_calculated_tax"] = True
    return fields, meta
