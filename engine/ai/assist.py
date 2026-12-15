"""Two small AI helpers for the people working the queue. Neither can approve anything.

A. Vendor email drafts. The model gets only facts (vendor, invoice and PO numbers, amounts, what is wrong),
   never the PDF. Before a draft is shown, every amount and every invoice or PO number in it must appear in
   those facts; if anything else appears, the draft is discarded and the template email is used.
B. PO suggestions. When an invoice is in review only because no PO could be matched, the model gets its
   lines and amounts and this vendor's open POs, and names the likeliest one. The rules then check the
   suggestion exactly as if it had been printed on the invoice; one that fails is never shown, and accepting
   one in the work queue runs the same checks again (queue.py).
"""
from __future__ import annotations

import json
import re

from .. import rules
from ..config import BUYER, Policy, sign_off
from ..parse import norm_invoice_no, norm_po
from . import catalogue, limits, providers
from .base import AILimitError, AIQuotaError, AIReadError, AIRequest, ModelSpec, load_json_object

AI_DRAFT_LABEL = "AI draft: review before sending"
DISCARDED_NOTE = "AI draft discarded: it mentioned details not in the invoice."
AMOUNT_SLACK = 1.0      # dollars: a draft may round an amount, not change it

# What the email must ask the vendor for, by why the invoice needs the vendor (vendor_reason).
ASKS = {
    "duplicate": "Tell them this invoice was already processed and will not be paid again; no corrected "
                 "invoice is needed.",
    "correction": "Ask for a corrected invoice that fixes the issues listed.",
    "over_billing": "Ask them to re-issue the invoice within what is left on the PO, or to tell us if our "
                    "procurement team has agreed a PO amendment.",
    "missing_number": "Ask for a corrected invoice that shows an invoice number.",
    "po_unclear": "Ask which purchase order this invoice bills against.",
}

EMAIL_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["subject", "body"],
                "properties": {"subject": {"type": "string", "description": "The subject line"},
                               "body": {"type": "string", "description": "The email text, from the greeting on"}}}
PO_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["po_number", "reason"],
             "properties": {"po_number": {"type": "string", "description": 'One of the listed PO numbers, or "none"'},
                            "reason": {"type": "string", "description": "One sentence a reviewer can check"}}}

EMAIL_PROMPT = """You write short, polite emails from the accounts-payable team of {company} to vendors.

Write one email to {vendor} about the invoice described in the facts below. {ask}
Use only these facts. Do not invent amounts, invoice numbers, PO numbers, dates, names or deadlines. Write any
amount exactly as the facts write it (for example $1,600.00). Keep it under 150 words, in plain English,
and end with "Thanks," and "Accounts Payable, {company}" on separate lines.

Return JSON with "subject" and "body".

Facts:
{facts}
"""

PO_PROMPT = """An invoice from {vendor} could not be matched to one of our purchase orders. Below are the
invoice's line items and amounts, and this vendor's open purchase orders with what is left on each.

Name the purchase order this invoice most likely bills against, or "none" if nothing fits. A PO fits only if
the invoice's amount before sales tax is no more than what is left on it. Give a one-sentence reason a reviewer can
check (for example: same glass-partition work; amount equals the PO balance).

Return JSON with "po_number" (exactly as listed, or "none") and "reason".

Invoice:
{invoice}

Open purchase orders:
{pos}
"""


# ---------------- which invoices need the vendor ----------------
def vendor_reason(result: dict) -> str | None:
    """Why this invoice needs an email to the vendor, or None if it doesn't (approved, on hold, or a problem
    on our side such as our name missing from the invoice). REJECT: duplicate | correction. REVIEW: over_billing |
    missing_number | po_unclear."""
    decision = result.get("decision")
    flagged = [c for c in result.get("checks", []) if c["action"] == decision]
    if decision == "REJECT":
        return "duplicate" if any(c["id"] == "dup" for c in flagged) else "correction"
    if decision != "REVIEW":
        return None
    if rules.over_billing(result):
        return "over_billing"
    if any(c["id"] == "required" and "invoice_number" in c["data"].get("missing", []) for c in flagged):
        return "missing_number"
    if any(c["id"] == "po" for c in flagged):
        return "po_unclear"
    return None


def email_facts(result: dict) -> dict:
    """Everything the email may mention, and nothing else. Amounts are written as the email should write them."""
    f = result.get("fields") or {}
    amounts = {"subtotal": f.get("subtotal"), "sales_tax": f.get("tax_total"), "total": f.get("total")}
    over = rules.over_billing(result)
    if over:
        amounts.update(over_by=over["data"]["over_by"], left_on_po=over["data"]["remaining"])
    return {
        "company": result.get("company") or BUYER["name"],
        "vendor": result.get("vendor_name") or f.get("vendor_name"),
        "invoice_number": f.get("invoice_number"),
        "invoice_date": f.get("invoice_date"),
        "po_number": result.get("po_matched"),
        "amounts": {name: rules.usd(value) for name, value in amounts.items() if value is not None},
        "issues": [c["message"] for c in result.get("checks", []) if c["action"] == result.get("decision")],
        "ask": ASKS[vendor_reason(result) or "correction"],
    }


def template_email(result: dict) -> str:
    """The plain email to the vendor, written from the facts. REJECTs keep the email the pipeline wrote."""
    if result.get("message"):
        return result["message"]
    facts, reason = email_facts(result), vendor_reason(result)
    a, po, date = facts["amounts"], facts["po_number"], facts["invoice_date"] or "(no date)"
    inv = facts["invoice_number"] or f"your invoice dated {date}"
    if reason == "over_billing":
        subject = f"{inv}: amount is over the PO balance"
        body = (f"{inv} bills {a.get('subtotal')} before sales tax against {po}, but only {a.get('left_on_po')} is left on "
                f"that PO, so it is over by {a.get('over_by')}. Please re-issue the invoice within the PO balance, or "
                "let us know if our procurement team has agreed a PO amendment.")
    elif reason == "missing_number":
        subject = f"Invoice number missing on your invoice dated {date}"
        against = f" against {po}" if po else ""
        body = (f"We received your invoice dated {date} for {a.get('total', 'the amount shown')}{against}, but it "
                "shows no invoice number, so we can't process it. Please send a corrected invoice that shows its "
                "invoice number.")
    elif reason == "po_unclear":
        subject = f"Which purchase order does {inv} bill against?"
        body = (f"We received {inv} for {a.get('total', 'the amount shown')}, but couldn't match it to a purchase "
                "order. Please tell us which purchase order it bills against, or re-issue it with the PO number "
                "printed.")
    else:
        subject = f"Correction needed on {inv}"
        body = f"We can't process {inv} as issued: {' '.join(facts['issues'])} Please send a corrected invoice."
    return f"Subject: {subject}\n\nHello {facts['vendor'] or 'vendor'} team,\n\n{body}\n\n{sign_off(facts['company'])}"


# ---------------- the fact check ----------------
# A dollar amount: $, US$ or USD before a number; or a number with digit-group commas or two decimals; or a
# number followed by "dollars".
AMOUNT = re.compile(r"(?:\$|\bUS\$|\bUSD)\s*(?P<marked>\d[\d,]*(?:\.\d+)?)"
                    r"|(?<![\w/.,-])(?P<plain>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d{2})(?![\w/-])"
                    r"|(?<![\w/.,-])(?P<word>\d+)\s*(?:dollars)", re.I)
# A word made of letters, digits, - and / (invoice and PO numbers such as NEC/2026/0003 or CON/DN/2026-27/0001)
WORD = re.compile(r"(?<![\w/-])[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*(?![\w/-])")
# A PO number written with a space: "PO 2026/0015", "PO No. 2026-15"
PO_WITH_SPACE = re.compile(r"\bPO[\s#:.]+(?:No\.?\s*)?20\d{2}\s*[-/]?\s*\d{1,5}\b", re.I)
TEXT_DATE = re.compile(r"\d{1,2}[-/][A-Za-z]{3,9}[-/]\d{2,4}")   # 4-Dec-2026
# Any other run of 3 or more digits standing on its own ("175000", "invoice 98765"): not part of a date,
# a decimal, a digit-grouped amount or a document number. A year such as 2027 is left alone.
BARE_NUMBER = re.compile(r"(?<![\w/.,:-])\d{3,}(?![\w/-]|[.,:]\d)")
YEAR = re.compile(r"(?:19|20)\d{2}")


def _amounts(text: str) -> list[tuple[str, float]]:
    """(as written, value) for each dollar amount in the text, in order."""
    found = []
    for m in AMOUNT.finditer(text):
        digits = (m.group("marked") or m.group("plain") or m.group("word")).replace(",", "")
        if digits:
            found.append((m.group(0).strip(" ,."), float(digits)))
    return found


def _bare_numbers(text: str) -> list[str]:
    """Bare digit runs in the text that the amount pattern didn't already take, in order."""
    taken = [m.span() for m in AMOUNT.finditer(text)]
    return [m.group(0) for m in BARE_NUMBER.finditer(text)
            if not any(start <= m.start() < end for start, end in taken) and not YEAR.fullmatch(m.group(0))]


def _is_number_id(word: str) -> bool:
    """An invoice or PO number has letters and digits, and either a - or / or at least 3 digits.
    Plain words, plain numbers, dates and short tokens like Q1 or 2nd are not."""
    digits = sum(ch.isdigit() for ch in word)
    if not digits or not re.search(r"[A-Za-z]", word) or TEXT_DATE.fullmatch(word):
        return False
    return "-" in word or "/" in word or digits >= 3


def _identifiers(text: str) -> list[tuple[str, str]]:
    """(as written, normalised) for each invoice or PO number in the text, in order, without repeats.
    Normalised the way the duplicate check compares numbers: LIT-2026-179 and LIT/2026/0179 are the same."""
    words = [m.group(0) for m in PO_WITH_SPACE.finditer(text)]
    words += [w for w in WORD.findall(text) if _is_number_id(w)]
    seen, found = set(), []
    for word in words:
        key = norm_invoice_no(word)
        if key not in seen:
            seen.add(key)
            found.append((word, key))
    return found


def _fact_values(value, texts: list[str], numbers: list[float]) -> None:
    """Collect every string and number in the facts."""
    if isinstance(value, dict):
        for v in value.values():
            _fact_values(v, texts, numbers)
    elif isinstance(value, list):
        for v in value:
            _fact_values(v, texts, numbers)
    elif isinstance(value, str):
        texts.append(value)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        numbers.append(float(value))


def fact_check(draft: str, facts: dict) -> list[str]:
    """Amounts and invoice or PO numbers in the draft that are not in the facts it was written from. Catches
    an AI draft that invents a figure or a document number before anyone could send it to a vendor."""
    texts, numbers = [], []
    _fact_values(facts, texts, numbers)
    known_text = "\n".join(texts)
    known_amounts = numbers + [value for _, value in _amounts(known_text)]
    known_ids = {key for _, key in _identifiers(known_text)}
    problems = [f"amount {shown}" for shown, value in _amounts(draft)
                if not any(abs(value - known) <= AMOUNT_SLACK for known in known_amounts)]
    problems += [f"number {shown}" for shown, key in _identifiers(draft) if key not in known_ids]
    # a bare figure is fine if it is a known amount, or the digits of a known number (0003 from NEC/2026/0003)
    known_digits = {d.lstrip("0") for d in re.findall(r"\d+", known_text)}
    problems += [f"number {digits}" for digits in _bare_numbers(draft)
                 if digits.lstrip("0") not in known_digits
                 and not any(abs(float(digits) - known) <= AMOUNT_SLACK for known in known_amounts)]
    return problems


# ---------------- asking the model ----------------
def _available_spec(model_id: str | None) -> ModelSpec:
    spec = catalogue.get_spec(model_id) if model_id else None
    if spec is None or not catalogue.is_available(spec):
        raise AIReadError(f"model '{model_id}' is not available")
    return spec


def _ask(spec: ModelSpec, prompt: str, schema: dict, name: str, parse):
    """One text-only request with its own reply schema. Counts against today's AI limit like a read, and a
    quota error counts toward hiding the model for the day."""
    if not limits.try_consume():
        raise AILimitError("Daily AI limit reached")
    request = AIRequest(prompt=prompt, input_mode="text", schema=schema, schema_name=name)
    try:
        value, _ = providers.make_reader(spec).ask_json(request, parse)
    except AIQuotaError:
        limits.record_quota_error(spec.id)
        raise
    except AIReadError:
        raise
    except Exception as e:  # anything else from a provider SDK: the helper is unavailable, the page carries on
        raise AIReadError(f"{type(e).__name__}: {e}") from e
    return value


def _short(error: Exception) -> str:
    return " ".join(str(error).split())[:160]


def _parse_email(reply) -> str:
    data = load_json_object(reply)
    subject, body = str(data.get("subject") or "").strip(), str(data.get("body") or "").strip()
    if not subject or not body:
        raise ValueError("expected a non-empty subject and body")
    return f"Subject: {subject}\n\n{body}"


def draft_vendor_email(model_id: str, facts: dict) -> dict:
    """An AI-written email to the vendor, kept only if it passes the fact check. Returns
    {text, ok, discarded, problems, note}: text is the draft when ok; otherwise show the template and the note.
    Raises AIReadError if model_id isn't an available model (then only the template is offered)."""
    spec = _available_spec(model_id)
    prompt = EMAIL_PROMPT.format(company=facts.get("company") or BUYER["name"], vendor=facts.get("vendor") or "the vendor",
                                 ask=facts.get("ask", ""),
                                 facts=json.dumps(facts, indent=2, ensure_ascii=False))
    try:
        text = _ask(spec, prompt, EMAIL_SCHEMA, "vendor_email", _parse_email)
    except AIReadError as e:
        return {"text": None, "ok": False, "discarded": False, "problems": [],
                "note": f"AI draft unavailable ({_short(e)}). Use the template."}
    problems = fact_check(text, facts)
    if problems:
        return {"text": None, "ok": False, "discarded": True, "problems": problems, "note": DISCARDED_NOTE}
    return {"text": text, "ok": True, "discarded": False, "problems": [], "note": None}


# ---------------- suggesting a PO ----------------
def needs_po(result: dict) -> bool:
    """In review only because no PO could be matched, for a known vendor: where a suggested PO can help."""
    flagged = [c for c in result.get("checks", []) if c["action"]]
    return (result.get("decision") == "REVIEW" and bool(result.get("vendor_id")) and bool(flagged)
            and all(c["id"] == "po" for c in flagged))


def _parse_po(reply) -> dict:
    data = load_json_object(reply)
    po_number, reason = str(data.get("po_number") or "").strip(), str(data.get("reason") or "").strip()
    if not po_number:
        raise ValueError('expected a po_number (or "none")')
    return {"po_number": po_number, "reason": reason or "No reason given."}


def _invoice_summary(fields: dict) -> dict:
    return {"invoice_number": fields.get("invoice_number"), "invoice_date": fields.get("invoice_date"),
            "line_items": [{"description": i.get("description"), "amount": rules.usd(i.get("amount"))}
                           for i in fields.get("line_items") or []],
            "amount_before_tax": rules.usd(fields.get("subtotal")), "sales_tax": rules.usd(fields.get("tax_total")),
            "total": rules.usd(fields.get("total"))}


def _po_summary(po: dict) -> dict:
    return {"po_number": po["po_number"], "description": po["description"],
            "left_on_po": rules.usd(po["amount_ex_tax"] - po["invoiced_to_date"])}


def suggest_po(model_id: str, fields: dict, vendor: dict, open_pos: list[dict],
               policy: Policy | None = None) -> dict | None:
    """The PO the AI thinks this invoice bills against, as {po_number, reason}, or None. A suggestion is
    returned only if the rules accept it: one of this vendor's open POs, with the invoice's amount within what
    is left on it (plus tolerance). Raises AIReadError if model_id isn't an available model."""
    spec = _available_spec(model_id)
    mine = [p for p in open_pos if p["vendor_id"] == vendor["vendor_id"] and p["status"] == "Open"]
    if not mine:
        return None
    prompt = PO_PROMPT.format(vendor=vendor.get("vendor_name") or vendor["vendor_id"],
                              invoice=json.dumps(_invoice_summary(fields), indent=2, ensure_ascii=False),
                              pos=json.dumps([_po_summary(p) for p in mine], indent=2, ensure_ascii=False))
    try:
        answer = _ask(spec, prompt, PO_SCHEMA, "po_suggestion", _parse_po)
    except AIReadError:
        return None
    if answer["po_number"].lower() == "none":
        return None
    checks = rules.check_chosen_po(fields, vendor, mine, answer["po_number"], policy or Policy())
    if any(c["action"] for c in checks):
        return None   # another vendor's PO, a closed one, or too little left on it: never shown
    return {"po_number": norm_po(answer["po_number"]), "reason": answer["reason"]}
