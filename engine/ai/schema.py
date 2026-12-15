"""What every AI model must return: one invoice record, the same for all providers.

InvoiceFields is the pydantic model the engine trusts. Its validators tidy the loose formats models sometimes
use ("$120,000.00", "12/04/2026", a rate of 15 meaning 15%), so a harmless formatting difference never costs a
repair round-trip. invoice_json_schema() is the same shape as plain JSON Schema, sent to the providers.
"""
from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, field_validator

from ..parse import to_date

NOT_PRINTED = {"", "null", "none", "n/a", "na", "-", "not printed", "not available"}


def _amount(value):
    """'$120,000.00' or 'USD 120000' -> 120000.0. Numbers pass through; anything unreadable becomes None."""
    if value is None or isinstance(value, (int, float)):
        return value
    cleaned = re.sub(r"(?i)usd|us\$|\$|,|\s", "", str(value))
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
    type: str | None = None          # e.g. Sales tax
    rate: float | None = None        # a fraction: 0.15 means 15%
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
    vendor_tax_id: str | None = None
    bill_to: str | None = None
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
    routing_number: str | None = None
    bank_change_notice: bool = False

    @field_validator("vendor_name", "bill_to", "invoice_number", "po_number", mode="before")
    @classmethod
    def tidy_text(cls, v):
        return _text(v)

    @field_validator("subtotal", "tax_total", "total", mode="before")
    @classmethod
    def parse_amounts(cls, v):
        return _amount(v)

    @field_validator("vendor_tax_id", "routing_number", "bank_account", mode="before")
    @classmethod
    def tidy_identifier(cls, v):
        v = _text(v)
        return re.sub(r"\s", "", v).upper() if v else None

    @field_validator("invoice_date", "due_date", mode="before")
    @classmethod
    def iso_date(cls, v):
        v = _text(v)
        return to_date(v) if v else None  # month-first; a date we can't parse counts as not read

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
        "type": _nullable("string", "What the tax is called on the invoice, e.g. Sales tax"),
        "rate": _nullable("number", "As a fraction, e.g. 0.15 for 15%"),
        "amount": _nullable("number")})
    return _strict_object({
        "vendor_name": _nullable("string"),
        "vendor_tax_id": _nullable("string", "Seller's EIN / federal tax ID, e.g. 94-1234567; null if not printed"),
        "bill_to": _nullable("string", "Name of the customer the invoice is billed to (Bill To / Sold To)"),
        "invoice_number": _nullable("string", "Exactly as printed; null if not printed"),
        "invoice_date": _nullable("string", "YYYY-MM-DD; US invoices are month-first"),
        "due_date": _nullable("string", "YYYY-MM-DD"),
        "po_number": _nullable("string", "Purchase order reference exactly as printed, or null. Never invent one."),
        "line_items": {"type": "array", "items": line_item},
        "subtotal": _nullable("number", "Amount before sales tax; null if only a tax-included total is printed"),
        "tax_lines": {"type": "array", "items": tax_line},
        "tax_total": _nullable("number"),
        "total": _nullable("number", "Final amount payable"),
        "tax_inclusive": {"type": "boolean", "description": "True if sales tax is included in the total and not shown separately"},
        "bank_account": _nullable("string"),
        "routing_number": _nullable("string", "9-digit bank routing (ABA) number"),
        "bank_change_notice": {"type": "boolean", "description": "True if the invoice says bank details are new or changed"},
    })


PROMPT = """You are reading a vendor invoice for an accounts-payable team in the United States.
Return the invoice's fields as JSON exactly as printed. Rules:
- Copy identifiers (invoice number, PO, EIN, account number, routing number) character for character.
- If a field is not printed, return null. Never guess or compute an invoice number or a PO number.
- Amounts are plain numbers in US dollars (no commas, no currency symbol).
- Dates are month-first in the US: 12/04/2026 is December 4, 2026. Return them as YYYY-MM-DD.
- Tax rates are fractions: 15% is 0.15.
- If only a total with sales tax included is printed, set tax_inclusive true and leave subtotal and tax lines empty."""


def build_prompt(text: str = "") -> str:
    """The shared instructions, plus the document's text layer or OCR text when there is any."""
    if not text.strip():
        return PROMPT
    return f"{PROMPT}\nInvoice text (may contain OCR errors):\n-----\n{text[:12000]}\n-----"
