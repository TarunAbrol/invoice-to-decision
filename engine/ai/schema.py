"""What every AI model must return: one invoice record, the same for all providers.

InvoiceFields is the pydantic model the engine trusts. Its validators tidy the loose formats models sometimes
use ("1,20,000", "04/12/2026", a rate of 9 meaning 9%), so a harmless formatting difference never costs a
repair round-trip. invoice_json_schema() is the same shape as plain JSON Schema, sent to the providers.
"""
from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, field_validator

from ..parse import to_date

NOT_PRINTED = {"", "null", "none", "n/a", "na", "-", "not printed", "not available"}


def _amount(value):
    """'Rs. 1,20,000.00' -> 120000.0. Numbers pass through; anything unreadable becomes None."""
    if value is None or isinstance(value, (int, float)):
        return value
    cleaned = re.sub(r"(?i)rs\.?|inr|₹|,|\s", "", str(value))
    try:
        return float(cleaned)
    except ValueError:
        return None


def _text(value):
    """Trim text; the ways models say 'not printed' become None."""
    if value is None:
        return None
    value = str(value).strip()
    return None if value.lower() in NOT_PRINTED else value


class LineItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None

    @field_validator("quantity", "unit_price", "amount", mode="before")
    @classmethod
    def parse_numbers(cls, v):
        return _amount(v)


class TaxLine(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: str | None = None          # CGST, SGST, IGST, UTGST or OTHER
    rate: float | None = None        # a fraction: 0.09 means 9%
    amount: float | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def parse_amount(cls, v):
        return _amount(v)

    @field_validator("rate", mode="before")
    @classmethod
    def rate_as_fraction(cls, v):
        v = _amount(str(v).replace("%", "")) if isinstance(v, str) else v
        return round(v / 100, 6) if v is not None and v > 1 else v


class InvoiceFields(BaseModel):
    model_config = ConfigDict(extra="ignore")
    vendor_name: str | None = None
    vendor_gstin: str | None = None
    buyer_gstin: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    po_number: str | None = None
    line_items: list[LineItem] = []
    subtotal: float | None = None
    tax_lines: list[TaxLine] = []
    tax_total: float | None = None
    total: float | None = None
    tax_inclusive: bool = False
    bank_account: str | None = None
    ifsc: str | None = None
    bank_change_notice: bool = False

    @field_validator("vendor_name", "invoice_number", "po_number", mode="before")
    @classmethod
    def tidy_text(cls, v):
        return _text(v)

    @field_validator("subtotal", "tax_total", "total", mode="before")
    @classmethod
    def parse_amounts(cls, v):
        return _amount(v)

    @field_validator("vendor_gstin", "buyer_gstin", "ifsc", "bank_account", mode="before")
    @classmethod
    def tidy_identifier(cls, v):
        v = _text(v)
        return re.sub(r"\s", "", v).upper() if v else None

    @field_validator("invoice_date", "due_date", mode="before")
    @classmethod
    def iso_date(cls, v):
        v = _text(v)
        return to_date(v) if v else None  # day-first; a date we can't parse counts as not read

    @field_validator("line_items", "tax_lines", mode="before")
    @classmethod
    def empty_list_for_null(cls, v):
        return v or []


def _nullable(kind: str, description: str = "") -> dict:
    out = {"type": [kind, "null"]}
    if description:
        out["description"] = description
    return out


def _strict_object(properties: dict) -> dict:
    """Every property required (nullable instead of optional) and nothing extra: what strict JSON modes need."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def invoice_json_schema() -> dict:
    line_item = _strict_object({"description": _nullable("string"), "quantity": _nullable("number"),
                                "unit_price": _nullable("number"), "amount": _nullable("number")})
    tax_line = _strict_object({
        "type": _nullable("string", "CGST, SGST, IGST, UTGST or OTHER"),
        "rate": _nullable("number", "As a fraction, e.g. 0.09 for 9%"),
        "amount": _nullable("number")})
    return _strict_object({
        "vendor_name": _nullable("string"),
        "vendor_gstin": _nullable("string", "Seller's 15-character GSTIN"),
        "buyer_gstin": _nullable("string", "GSTIN of the billed-to party"),
        "invoice_number": _nullable("string", "Exactly as printed; null if not printed"),
        "invoice_date": _nullable("string", "YYYY-MM-DD; Indian invoices are day-first"),
        "due_date": _nullable("string", "YYYY-MM-DD"),
        "po_number": _nullable("string", "Purchase order reference exactly as printed, or null. Never invent one."),
        "line_items": {"type": "array", "items": line_item},
        "subtotal": _nullable("number", "Taxable value before GST; null if only an inclusive total is printed"),
        "tax_lines": {"type": "array", "items": tax_line},
        "tax_total": _nullable("number"),
        "total": _nullable("number", "Final amount payable"),
        "tax_inclusive": {"type": "boolean", "description": "True if GST is included in the total and not shown separately"},
        "bank_account": _nullable("string"),
        "ifsc": _nullable("string"),
        "bank_change_notice": {"type": "boolean", "description": "True if the invoice says bank details are new or changed"},
    })


PROMPT = """You are reading a vendor invoice for an accounts-payable team in India.
Return the invoice's fields as JSON exactly as printed. Rules:
- Copy identifiers (invoice number, PO, GSTIN, account number, IFSC) character for character.
- If a field is not printed, return null. Never guess or compute an invoice number or a PO number.
- Amounts are plain numbers in rupees (no commas, no currency symbol).
- Dates are day-first in India: 04/12/2026 is 4 December 2026. Return them as YYYY-MM-DD.
- Tax rates are fractions: 9% is 0.09.
- If only a total inclusive of GST is printed, set tax_inclusive true and leave subtotal and tax lines empty."""


def build_prompt(text: str = "") -> str:
    """The shared instructions, plus the document's text layer or OCR text when there is any."""
    if not text.strip():
        return PROMPT
    return f"{PROMPT}\nInvoice text (may contain OCR errors):\n-----\n{text[:12000]}\n-----"
