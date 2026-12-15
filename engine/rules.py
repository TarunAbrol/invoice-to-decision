"""Stages 3-6: the checks. Each check returns a small dict so the UI and the audit log can show it.

outcome: pass | info | warn | fail
action:  None (no effect) | REVIEW (a person must look) | HOLD (do not pay: fraud risk) | REJECT (send back to vendor)
"""
from __future__ import annotations

import difflib
import re
from datetime import date, datetime, timedelta

from . import gst
from .config import BUYER, GST_RATE, Policy
from .extract import norm_invoice_no, norm_po

STOP = {"and", "with", "for", "the", "of", "in", "incl", "units", "unit", "nos", "pcs", "months", "month"}


def chk(id, label, outcome, message, action=None, **data):
    return {"id": id, "label": label, "outcome": outcome, "action": action, "message": message, "data": data}


def rs(x):
    """Indian-style rupee string for messages."""
    if x is None:
        return "-"
    neg, x = x < 0, abs(round(x))
    s = str(int(x))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        parts.insert(0, head) if head else None
        s = ",".join(parts) + "," + tail
    return ("-" if neg else "") + "Rs " + s


def _d(s):
    try:
        return datetime.fromisoformat(s).date() if s else None
    except ValueError:
        return None


# ---------------- Stage 3: validate the document itself ----------------
def validate(f: dict, read_method: str, policy: Policy, today: date | None = None,
             company: dict = BUYER) -> list[dict]:
    """The checks on the invoice itself. company is who the invoice must be billed to (name, gstin, state_code)."""
    today = today or date.today()
    out = []
    exact = read_method == "text-layer"  # arithmetic errors on a clean PDF are the vendor's; on OCR they may be ours

    missing = [k for k in ("invoice_number", "invoice_date", "total") if not f.get(k)]
    if not (f.get("vendor_gstin") or f.get("vendor_name")):
        missing.append("vendor identity")
    if missing:
        out.append(chk("required", "Required fields", "fail", f"Missing: {', '.join(missing)}. Ask the vendor for a "
                       "complete invoice.", "REVIEW", missing=missing))
    else:
        out.append(chk("required", "Required fields", "pass", "Invoice number, date, total and vendor are present."))

    g = f.get("vendor_gstin")
    if g:
        if not gst.is_valid(g):
            out.append(chk("gstin", "Vendor GSTIN", "fail", f"{g} fails the GSTIN checksum: typo, misread or fake.", "REVIEW"))
        elif f.get("vendor_gstin_repaired"):
            out.append(chk("gstin", "Vendor GSTIN", "info", f"{g} valid after fixing OCR misreads (e.g. O read for 0)."))
        else:
            out.append(chk("gstin", "Vendor GSTIN", "pass", f"{g} has a valid format and checksum."))

    # an invoice billed to another GSTIN can't be claimed as our input tax credit
    b = f.get("buyer_gstin")
    if b == company["gstin"]:
        out.append(chk("buyer", "Billed to us", "pass", f"Addressed to {company['name']} ({b})."))
    else:
        out.append(chk("buyer", "Billed to us", "warn", f"Our GSTIN {company['gstin']} is not on the invoice "
                       f"(found {b or 'none'}). Input tax credit could be lost.", "REVIEW"))

    sub, tax, tot = f.get("subtotal"), f.get("tax_total"), f.get("total")
    items = f.get("line_items") or []
    slack = policy.rounding_slack
    if items and sub is not None:
        s = round(sum((i.get("amount") or 0) for i in items), 2)
        if abs(s - sub) > slack and not f.get("tax_inclusive"):
            out.append(chk("lines", "Line items add up", "fail", f"Lines sum to {rs(s)} but subtotal says {rs(sub)}.",
                           "REJECT" if exact else "REVIEW"))
        else:
            out.append(chk("lines", "Line items add up", "pass", f"{len(items)} line(s) sum to the subtotal."))

    if f.get("tax_inclusive"):
        out.append(chk("tax", "GST amount", "info", f"Tax is included in the total. Back-calculated taxable value "
                       f"{rs(sub)} and GST {rs(tax)} at 18%."))
    elif sub is not None and tax is not None:
        expected = round(sub * GST_RATE, 2)
        if abs(expected - tax) > slack:
            out.append(chk("tax", "GST amount", "fail", f"GST shown is {rs(tax)}; 18% of {rs(sub)} is {rs(expected)} "
                           f"(difference {rs(tax - expected)}).", "REJECT" if exact else "REVIEW",
                           expected=expected, shown=tax))
        else:
            out.append(chk("tax", "GST amount", "pass", f"GST {rs(tax)} is 18% of {rs(sub)}."))
        if tot is not None and abs(sub + tax - tot) > slack:
            out.append(chk("total", "Total adds up", "fail", f"{rs(sub)} + {rs(tax)} = {rs(sub + tax)}, but total says "
                           f"{rs(tot)}.", "REJECT" if exact else "REVIEW"))
        elif tot is not None:
            out.append(chk("total", "Total adds up", "pass", f"Subtotal + GST = total ({rs(tot)})."))

    # GST type depends on whether vendor and buyer are in the same state
    types = {t.get("type") for t in f.get("tax_lines") or []}
    vs = gst.state_code(g)
    if types and vs:
        intra = vs == company["state_code"]
        ok = (types >= {"CGST", "SGST"}) if intra else ("IGST" in types)
        want = "CGST + SGST (same state)" if intra else "IGST (different state)"
        if ok:
            out.append(chk("gsttype", "GST type", "pass", f"{want} is correct for this vendor."))
        else:
            out.append(chk("gsttype", "GST type", "fail", f"Expected {want}, invoice shows {', '.join(sorted(types))}. "
                           "Input tax credit would be rejected.", "REVIEW"))

    d, due = _d(f.get("invoice_date")), _d(f.get("due_date"))
    if d:
        if d > today:
            out.append(chk("date", "Invoice date", "fail", f"Dated {d}, which is in the future.", "REVIEW"))
        elif (today - d).days > policy.max_invoice_age_days:
            out.append(chk("date", "Invoice date", "warn", f"Dated {d}: older than {policy.max_invoice_age_days} days.",
                           "REVIEW"))
        else:
            out.append(chk("date", "Invoice date", "pass", f"Dated {d}."))
    if d and due and due < d:
        out.append(chk("due", "Due date", "warn", f"Due date {due} is before the invoice date.", None))
    return out


# ---------------- Stage 4: vendor master + bank ----------------
def verify_vendor(f: dict, vendors: list[dict]) -> tuple[dict | None, list[dict]]:
    out = []
    g = f.get("vendor_gstin")
    v = next((x for x in vendors if g and x["gstin"] == g), None)
    if v:
        out.append(chk("vendor", "Known vendor", "pass", f"{v['vendor_name']} ({v['vendor_id']}) matched by GSTIN."))
    else:
        name = (f.get("vendor_name") or "").lower()
        best = max(vendors, key=lambda x: difflib.SequenceMatcher(None, name, x["vendor_name"].lower()).ratio(),
                   default=None)
        score = difflib.SequenceMatcher(None, name, best["vendor_name"].lower()).ratio() if best and name else 0
        if best and score >= 0.85:
            v = best
            out.append(chk("vendor", "Known vendor", "fail", f"Name matches {v['vendor_name']} but GSTIN {g or 'missing'} "
                           f"differs from master ({v['gstin']}). Possible impersonation.", "HOLD"))
        else:
            out.append(chk("vendor", "Known vendor", "fail", f"No vendor in master with GSTIN {g or '-'} or a similar "
                           "name. Route to procurement for onboarding.", "REVIEW"))
            return None, out

    if str(v.get("approved", "")).lower() != "yes":
        out.append(chk("approved", "Approved vendor", "fail", f"{v['vendor_name']} is not approved for payment.", "REVIEW"))
    else:
        out.append(chk("approved", "Approved vendor", "pass", "Vendor is approved for payment."))

    acct, ifsc = f.get("bank_account"), f.get("ifsc")
    if acct or ifsc:
        same = (not acct or acct == v["bank_account"]) and (not ifsc or ifsc == v["ifsc"])
        if same:
            out.append(chk("bank", "Bank details", "pass", f"Account ending {v['bank_account'][-4:]} matches the vendor master."))
        else:
            notice = " The invoice itself announces new bank details." if f.get("bank_change_notice") else ""
            out.append(chk("bank", "Bank details", "fail", f"Invoice asks for payment to account ending {acct[-4:] if acct else '?'} "
                           f"(IFSC {ifsc or '?'}); master has ending {v['bank_account'][-4:]} (IFSC {v['ifsc']}).{notice} "
                           "Classic payment-fraud pattern.", "HOLD", invoice_account=acct, master_account=v["bank_account"]))
    else:
        out.append(chk("bank", "Bank details", "info", "No bank details on invoice; payment goes to the account on file."))
    return v, out


# ---------------- Stage 5: duplicates ----------------
def check_duplicates(f: dict, v: dict | None, ledger: list[dict], prior_runs: list[dict], policy: Policy) -> list[dict]:
    out = []
    if prior_runs:
        ids = ", ".join(f"#{r['id']} ({r['decision']})" for r in prior_runs)
        out.append(chk("samefile", "Same file seen before", "info", f"This exact file was processed in run {ids}."))
    if not v:
        return out
    n = norm_invoice_no(f.get("invoice_number"))
    mine = [l for l in ledger if l["vendor_id"] == v["vendor_id"]]
    exact = next((l for l in mine if norm_invoice_no(l["invoice_number"]) == n), None)
    if exact:
        out.append(chk("dup", "Duplicate check", "fail", f"Already in the ledger as {exact['invoice_number']} "
                       f"({exact['status']}; {exact.get('note') or ''}). '{f.get('invoice_number')}' is the same number "
                       "written differently.", "REJECT", ledger_id=exact["id"]))
        return out
    d = _d(f.get("invoice_date"))
    for l in mine:
        ld = _d(l["invoice_date"])
        if f.get("total") and abs((l["total"] or 0) - f["total"]) <= 1 and d and ld and abs((d - ld).days) <= policy.dup_window_days:
            out.append(chk("dup", "Duplicate check", "warn", f"Different number but same amount ({rs(f['total'])}) and "
                           f"date within {policy.dup_window_days} days of {l['invoice_number']}. Possible re-billing.", "REVIEW"))
            return out
    out.append(chk("dup", "Duplicate check", "pass", f"No earlier invoice from this vendor with this number or amount."))
    return out


# ---------------- Stage 6: purchase order ----------------
def over_billing(result: dict) -> dict | None:
    """The failed 'Amount vs PO' check of a processed invoice, when it goes past what is left on its PO."""
    return next((c for c in result.get("checks", [])
                 if c["id"] == "amount" and c["outcome"] == "fail" and "over_by" in (c.get("data") or {})), None)


def check_chosen_po(f: dict, v: dict, pos: list[dict], po_number: str, policy: Policy) -> list[dict]:
    """The PO and amount checks re-run as if po_number were printed on the invoice. Catches a PO picked by a
    person or suggested by the AI that belongs to another vendor, is closed, or has too little left on it."""
    _, checks, _ = match_po({**f, "po_number": po_number}, v, pos, policy)
    return checks


def _tokens(s: str) -> set[str]:
    toks = set()
    for t in re.findall(r"[a-z]+", (s or "").lower()):
        if len(t) < 3 or t in STOP:
            continue
        toks.add(t[:-1] if t.endswith("s") and len(t) > 4 else t)
    return toks


def match_po(f: dict, v: dict | None, pos: list[dict], policy: Policy,
             email_pos: list[str] | None = None) -> tuple[dict | None, list[dict], dict]:
    """Find the PO the invoice bills: the one printed on it; else one the email it came with names (email_pos,
    normalised PO numbers); else the open PO of this vendor that fits its amount and items best."""
    out, info = [], {"method": None}
    if not v:
        out.append(chk("po", "Purchase order", "info", "Skipped: vendor unknown."))
        return None, out, info
    sub = f.get("subtotal")
    raw = f.get("po_number")
    po = None
    named = email_pos or []
    theirs = [n for n in named if any(p["po_number"] == n and p["vendor_id"] == v["vendor_id"] for p in pos)]
    if raw:
        key = norm_po(raw)
        po = next((p for p in pos if p["po_number"] == key), None)
        info.update(method="explicit", printed=raw, normalised=key)
        if not po:
            out.append(chk("po", "Purchase order", "fail", f"Invoice cites {raw} (read as {key}); no such PO.", "REVIEW"))
            return None, out, info
        if po["vendor_id"] != v["vendor_id"]:
            out.append(chk("po", "Purchase order", "fail", f"{key} belongs to another vendor.", "REVIEW"))
            return None, out, info
        note = f" (printed as '{raw}')" if raw != key else ""
        out.append(chk("po", "Purchase order", "pass", f"Matched {key}{note}: {po['description']}."))
        # The email names another of this vendor's POs: the vendor may have billed the wrong one. The invoice is
        # the document of record, so it is used, but the AP team should see the difference.
        others = [n for n in theirs if n != key]
        if others:
            out.append(chk("po_email", "PO in the email", "warn", f"The email names {', '.join(others)} but the "
                           f"invoice prints {key}; matched the invoice's."))
    elif len(theirs) == 1:
        # No PO printed, but the email names one of this vendor's POs: an implied reference, checked like a printed one.
        po = next(p for p in pos if p["po_number"] == theirs[0])
        info.update(method="email", from_email=po["po_number"])
        out.append(chk("po", "Purchase order", "pass", f"No PO printed. The email names {po['po_number']}, one of "
                       f"this vendor's POs: matched {po['po_number']} ({po['description']})."))
    else:
        if named:  # the email's POs can't settle it: say why, then infer as usual
            why = "more than one is this vendor's PO" if theirs else "none is this vendor's PO"
            out.append(chk("po_email", "PO in the email", "info", f"The email names {', '.join(named)}, but {why}: "
                           "the PO is inferred from amount and items instead."))
        cands = [p for p in pos if p["vendor_id"] == v["vendor_id"] and p["status"] == "Open"]
        inv_tokens = _tokens(" ".join(i.get("description", "") for i in f.get("line_items") or []))
        scored = []
        for p in cands:
            remaining = p["amount_ex_tax"] - p["invoiced_to_date"]
            amt = max(0.0, 1 - abs(remaining - (sub or 0)) / max(remaining, sub or 1, 1))
            pt = _tokens(p["description"])
            desc = len(inv_tokens & pt) / min(len(inv_tokens), len(pt)) if inv_tokens and pt else 0
            scored.append({"po": p["po_number"], "score": round(0.6 * amt + 0.4 * desc, 3),
                           "amount_fit": round(amt, 3), "description_fit": round(desc, 3)})
        scored.sort(key=lambda x: -x["score"])
        info.update(method="inferred", candidates=scored)
        if not scored:
            out.append(chk("po", "Purchase order", "fail", "No PO on the invoice and no open PO for this vendor.", "REVIEW"))
            return None, out, info
        best = scored[0]
        margin = best["score"] - (scored[1]["score"] if len(scored) > 1 else 0)
        if best["score"] >= policy.infer_min_score and margin >= policy.infer_min_margin:
            po = next(p for p in pos if p["po_number"] == best["po"])
            out.append(chk("po", "Purchase order", "info", f"No PO printed. Inferred {po['po_number']} ({po['description']}) "
                           f"from amount and item match: score {best['score']:.2f} vs next {best['score'] - margin:.2f} "
                           f"across {len(scored)} open PO(s).", None, candidates=scored))
        else:
            out.append(chk("po", "Purchase order", "fail", f"No PO printed and no clear match among {len(scored)} open "
                           f"PO(s) (best {best['po']} at {best['score']:.2f}). A person must pick the PO.", "REVIEW",
                           candidates=scored))
            return None, out, info

    if po["status"] != "Open":
        out.append(chk("postatus", "PO status", "fail", f"{po['po_number']} is {po['status']} (fully billed).", "REVIEW"))
        return po, out, info

    if sub is None:
        out.append(chk("amount", "Amount vs PO", "fail", "No taxable value read, so the PO balance can't be checked.", "REVIEW"))
        return po, out, info
    cap, billed = po["amount_ex_tax"], po["invoiced_to_date"]
    tol = min(cap * policy.tolerance_pct / 100, policy.tolerance_abs)
    after = billed + sub
    remaining = cap - billed
    info.update(po_value=cap, billed_before=billed, this_invoice=sub, billed_after=after, tolerance=tol)
    if after <= cap + tol:
        part = "" if abs(after - cap) <= tol else f" Partial billing: {rs(cap - after)} left on the PO after this."
        out.append(chk("amount", "Amount vs PO", "pass", f"{rs(sub)} against {rs(remaining)} remaining on "
                       f"{po['po_number']} ({rs(billed)} of {rs(cap)} billed before).{part}"))
    else:
        out.append(chk("amount", "Amount vs PO", "fail", f"This invoice ({rs(sub)}) takes {po['po_number']} to {rs(after)} "
                       f"against a PO value of {rs(cap)}: over by {rs(after - cap)} (tolerance {rs(tol)}). "
                       f"Only {rs(max(remaining, 0))} is left on the PO.", "REVIEW",
                       over_by=after - cap, remaining=max(remaining, 0)))
    return po, out, info
