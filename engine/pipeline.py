"""The end-to-end process: PDF in, reasoned decision out, every stage logged.

    read -> extract -> validate -> verify vendor -> duplicates -> match PO -> decide

Call run(pdf_bytes, file_name, db=workspace_db, on_stage=callback). The callback receives an event when
each stage starts and finishes, which is what drives the live run view in the app.
"""
from __future__ import annotations

import copy
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import company_data, rules, settings, store
from .config import Policy, sign_off
from .extract import CrossCheck, extract
from .reader import page_list, read_pdf

PRIORITY = {"HOLD": 4, "REJECT": 3, "REVIEW": 2, "APPROVE": 1}

# Read confidence starts at 1.0 and is multiplied by each factor that applies (the How it works tab shows these).
OCR_FACTOR = 0.9              # read by OCR or from a page image, not an exact text layer
EIN_REPAIRED_FACTOR = 0.95    # the EIN was only valid after fixing likely OCR misreads
PO_INFERRED_FACTOR = 0.9      # no PO printed: inferred from amount and items, or taken from the email
DISAGREE_FACTOR = 0.6         # the AI and rules readers disagree (and a person must look)
UNCONFIRMED_FACTOR = 0.9      # the rules reader could not confirm a field the AI read
MIN_CONFIDENCE = 0.7          # below this, an APPROVE goes to a person instead
HIGH_CONFIDENCE, MEDIUM_CONFIDENCE = 0.9, 0.75
CONFIDENCE_FACTORS = [
    ("Read by OCR or from a page image, not a text layer", OCR_FACTOR),
    ("Vendor EIN valid only after fixing OCR misreads", EIN_REPAIRED_FACTOR),
    ("No PO printed: PO inferred, or taken from the email", PO_INFERRED_FACTOR),
    ("AI and rules readers disagree (also sent for review)", DISAGREE_FACTOR),
    ("Rules reader could not confirm a field the AI read", UNCONFIRMED_FACTOR),
]
STAGES = ["Read document", "Extract fields", "Validate invoice", "Verify vendor & bank",
          "Check duplicates", "Match purchase order", "Decide"]


def _stage_status(checks):
    acts = [c["action"] for c in checks if c["action"]]
    if acts:
        return max(acts, key=lambda a: PRIORITY[a])
    return "warn" if any(c["outcome"] == "warn" for c in checks) else "ok"


def consensus_check(cross: CrossCheck) -> tuple[dict | None, float]:
    """Readers agree: catches an AI misread before it becomes a payment. Returns (check or None, confidence factor)."""
    if cross.skipped:
        return None, 1.0
    if cross.disagreements:
        return rules.chk("consensus", "Readers agree", "fail", "AI and rules readers disagree on: "
                         + "; ".join(cross.disagreements) + ". A person should confirm.", "REVIEW"), DISAGREE_FACTOR
    if cross.unconfirmed:
        return rules.chk("consensus", "Readers agree", "info",
                         f"Rules reader could not confirm: {', '.join(cross.unconfirmed)}."), UNCONFIRMED_FACTOR
    return rules.chk("consensus", "Readers agree", "pass", "AI and rules readers agree on number, PO and amounts."), 1.0


def run(pdf_bytes: bytes, file_name: str, policy: Policy | None = None, *, db: Path, model_id: str | None = None,
        fresh: bool = False, on_stage=None, today: date | None = None, fields_override: dict | None = None,
        email: dict | None = None) -> dict:
    """Process one invoice.

    db: the workspace database the run reads master data from and records itself in.
    email: the email the PDF came with (sender, subject, received_at, po_refs), or None for an upload or sample.
    model_id: catalogue id of the AI reader, or None for rules + OCR only. fresh: skip the AI cache.
    fields_override is a test/evaluation hook: use these fields instead of reading the document
    (every check and the decision run exactly as normal).
    """
    policy = policy or Policy()
    today = today or settings.demo_today()   # None: the real date
    store.ensure(db)
    company = company_data.company(db)   # who the invoices must be billed to: the demo company or the account's own
    emit = on_stage or (lambda e: None)
    t_run = time.perf_counter()
    result = {"file_name": file_name, "company": company["name"], "checks": [], "stages": []}
    if email:
        result["email"] = {k: email.get(k) for k in ("sender", "subject", "received_at")}

    def stage(idx, fn):
        name = STAGES[idx]
        started = datetime.now().isoformat(timespec="seconds")
        emit({"idx": idx, "name": name, "state": "running"})
        t0 = time.perf_counter()
        summary, checks, detail = fn()
        ms = int((time.perf_counter() - t0) * 1000)
        status = _stage_status(checks) if checks else "ok"
        ev = {"idx": idx, "name": name, "state": "done", "status": status, "ms": ms,
              "summary": summary, "checks": checks, "detail": detail}
        result["stages"].append(ev)
        result["checks"] += checks
        if run_id:
            store.log_stage(db, run_id, idx, name, status, started, ms, summary, {"checks": checks, "detail": detail})
        emit(ev)
        return detail

    # 1. read
    run_id = None
    rd = read_pdf(pdf_bytes)
    run_id = store.start_run(db, file_name, rd.file_hash)
    result["run_id"] = run_id

    def s_read():
        conf = f", OCR confidence {rd.ocr_confidence:.0%}" if rd.ocr_confidence is not None else ""
        how = {"text-layer": "Read the PDF's text layer (exact)", "ocr": "No text layer: scanned image, read with OCR",
               "none": "Could not read any text"}.get(rd.method)
        if rd.method == "mixed":
            typed = [n for n in range(1, rd.pages + 1) if n not in rd.scanned_pages]
            how = (f"Mixed PDF: {page_list(typed)} from its text layer, {page_list(rd.scanned_pages)} scanned and "
                   "read with OCR")
        checks = []
        if fields_override is not None:
            how = f"{how}; fields supplied directly instead of reading"
        elif rd.method == "none" and model_id and rd.images:
            how = "No text layer and no OCR available: the AI reader will read the page image directly"
        elif rd.method == "none":
            checks.append(rules.chk("read", "Readable", "fail", "No text found and no LLM to read the image. "
                                    "Needs review or a clearer scan.", "REVIEW"))
        elif rd.method == "mixed" and rd.ocr_confidence is None and not model_id:
            # the typed pages were read, but a scanned page wasn't: what is checked may not be the invoice
            checks.append(rules.chk("read", "Readable", "fail", f"{page_list(rd.scanned_pages).capitalize()} "
                                    "is scanned and could not be read (no OCR and no AI reader). Needs review.",
                                    "REVIEW"))
        source = f'From email: {email.get("sender")}, "{email.get("subject")}". ' if email else ""
        return (f"{source}{how}{conf}. {rd.pages} page(s), {len(rd.text)} characters.", checks,
                {"method": rd.method, "pages": rd.pages, "scanned_pages": rd.scanned_pages, "chars": len(rd.text),
                 "ocr_confidence": rd.ocr_confidence, "notes": rd.notes,
                 "file_hash": rd.file_hash[:16], "text": rd.text[:4000]})
    stage(0, s_read)

    # 2. extract
    if fields_override is not None:
        fields = copy.deepcopy(fields_override)
        meta = {"reader": "injected", "cross_check": None, "ai": None, "ai_notice": None}
    else:
        fields, meta = extract(rd.text, rd.images, pdf_bytes, model_id, fresh, company)
    result["fields"] = fields
    result["ai"] = meta["ai"]
    result["ai_notice"] = meta["ai_notice"]   # why the AI reader was not used, in plain words (or None)
    cross = CrossCheck(**meta["cross_check"]) if meta.get("cross_check") else None
    read_box = {"consensus_factor": 1.0}

    def s_extract():
        checks = []
        if meta["ai_notice"]:  # AI reader unavailable: the person sees why the rules reader was used instead
            checks.append(rules.chk("ai", "AI reader", "warn", meta["ai_notice"]))
        if cross:
            check, read_box["consensus_factor"] = consensus_check(cross)
            if check:
                checks.append(check)
        n_found = sum(1 for k in ("invoice_number", "invoice_date", "po_number", "subtotal", "total", "vendor_tax_id",
                                  "bank_account") if fields.get(k))
        single = " (single reader: the rules reader had no text to cross-check)" if cross and cross.skipped else ""
        return (f"Reader: {meta['reader']}{single}. Found {n_found}/7 key fields and {len(fields.get('line_items') or [])} line item(s).",
                checks, {"meta": meta, "fields": fields})
    stage(1, s_extract)

    # 3. validate
    # If the two readers disagree, an arithmetic failure may be our misread, not the vendor's error:
    # pass "uncertain" so validation flags it for review instead of rejecting the vendor's invoice.
    trust = rd.method if not (cross and cross.disagreements) else "uncertain"
    stage(2, lambda: ("Arithmetic, sales tax, EIN and dates.", rules.validate(fields, trust, policy, today, company), {}))

    # 4. vendor
    vendors = store.vendors(db)
    vendor_box = {}

    def s_vendor():
        v, checks = rules.verify_vendor(fields, vendors)
        vendor_box["v"] = v
        return ((f"{v['vendor_name']} ({v['vendor_id']})" if v else "Vendor not found in master."), checks,
                {"vendor": v})
    stage(3, s_vendor)
    v = vendor_box.get("v")
    result["vendor_name"] = v["vendor_name"] if v else fields.get("vendor_name")
    result["vendor_id"] = v["vendor_id"] if v else None

    # 5. duplicates
    stage(4, lambda: ("Compared with the AP ledger (approved and paid invoices).",
                      rules.check_duplicates(fields, v, store.ledger(db), store.runs_with_hash(db, rd.file_hash), policy),
                      {}))

    # 6. PO
    po_box = {}

    def s_po():
        po, checks, info = rules.match_po(fields, v, store.purchase_orders(db), policy,
                                          email_pos=(email or {}).get("po_refs"))
        po_box["po"], po_box["info"] = po, info
        return ((f"{po['po_number']} ({info['method']})" if po else "No PO matched."), checks, info)
    stage(5, s_po)
    po = po_box.get("po")
    result["po_matched"] = po["po_number"] if po else None
    result["po_info"] = po_box.get("info")

    # 7. decide
    def s_decide():
        acts = [c for c in result["checks"] if c["action"]]
        decision = max((c["action"] for c in acts), key=lambda a: PRIORITY[a], default="APPROVE")

        # confidence in what we read
        conf = 1.0
        if rd.method != "text-layer":  # OCR or image-only reads are less certain than a text layer
            conf *= OCR_FACTOR
        if fields.get("vendor_tax_id_repaired"):
            conf *= EIN_REPAIRED_FACTOR
        if (po_box.get("info") or {}).get("method") in ("inferred", "email"):  # the invoice prints no PO
            conf *= PO_INFERRED_FACTOR
        conf *= read_box["consensus_factor"]  # DISAGREE_FACTOR or UNCONFIRMED_FACTOR when the readers differ
        if decision == "APPROVE" and conf < MIN_CONFIDENCE:
            decision = "REVIEW"
            acts.append(rules.chk("conf", "Read confidence", "warn",
                                  f"Confidence {conf:.0%} is below {MIN_CONFIDENCE:.0%}.", "REVIEW"))
        level = "High" if conf >= HIGH_CONFIDENCE else "Medium" if conf >= MEDIUM_CONFIDENCE else "Low"

        reasons = [c["message"] for c in acts if c["action"] == decision] or \
                  [c["message"] for c in result["checks"] if c["outcome"] == "info"]
        others = [c["message"] for c in acts if c["action"] != decision]
        headline, next_action, message = _explain(decision, fields, v, po, po_box.get("info") or {}, acts,
                                                  company["name"])
        result.update(decision=decision, confidence=round(conf, 2), confidence_level=level, reasons=reasons,
                      other_flags=others, headline=headline, next_action=next_action, message=message)
        if decision == "APPROVE" and v:
            store.add_to_ledger(db, {"vendor_id": v["vendor_id"], "invoice_number": fields.get("invoice_number"),
                                 "invoice_date": fields.get("invoice_date"), "po_number": po["po_number"] if po else None,
                                 "subtotal": fields.get("subtotal"), "tax": fields.get("tax_total"),
                                 "total": fields.get("total"), "note": f"Auto-approved in run #{run_id}",
                                 "source_run": run_id})
        return (f"{decision}: {headline}", [], {"decision": decision, "confidence": conf})
    stage(6, s_decide)

    ms = int((time.perf_counter() - t_run) * 1000)
    result["duration_ms"] = ms
    store.finish_run(db, run_id, result, ms)
    return result


def _explain(decision, f, v, po, po_info, acts, company_name):
    usd = rules.usd
    inv = f.get("invoice_number") or "this invoice"
    vend = v["vendor_name"] if v else (f.get("vendor_name") or "the vendor")
    if decision == "APPROVE":
        due = f.get("due_date")
        if not due and f.get("invoice_date") and v:
            due = (date.fromisoformat(f["invoice_date"]) + timedelta(days=int(v["payment_terms_days"]))).isoformat()
        extra = []
        if po_info.get("method") == "inferred":
            extra.append(f"PO {po['po_number']} was inferred, not printed")
        elif po_info.get("method") == "email":
            extra.append(f"PO {po['po_number']} was taken from the email, not printed")
        if po_info.get("billed_after") is not None and po_info["billed_after"] < po_info["po_value"] - po_info["tolerance"]:
            extra.append(f"{usd(po_info['po_value'] - po_info['billed_after'])} still open on the PO")
        head = f"{inv} from {vend} matches {po['po_number'] if po else 'its PO'}; all checks passed" + (
            f" ({'; '.join(extra)})" if extra else "") + "."
        nxt = f"Posted to the AP ledger. Schedule {usd(f.get('total'))} for payment on {due or 'the due date'} to the " \
              f"account on file ending {v['bank_account'][-4:] if v else '????'}."
        return head, nxt, None

    if decision == "HOLD":
        head = f"Payment blocked: {inv} from {vend} fails a fraud check."
        phone = v.get("phone_on_file") if v else None
        nxt = (f"Do not pay. Call {vend} on the number in the vendor master ({phone or 'on file'}), not any number on the "
               "invoice, to confirm the bank change. Escalate to the finance controller. Any bank change must come "
               "through the vendor-update process with a voided check or bank letter.")
        return head, nxt, None

    if decision == "REJECT":
        main = [c for c in acts if c["action"] == "REJECT"]
        why = " ".join(c["message"] for c in main)
        if any(c["id"] == "dup" for c in main):
            head = f"Duplicate: {inv} from {vend} was already processed."
            nxt = "Do not pay. Tell the vendor it is already processed; no corrected invoice needed."
            msg = (f"Subject: {inv} already processed\n\nHello {vend} team,\n\nWe received {inv} again. It matches an "
                   "invoice we have already processed, so we will not pay it a second time. If you believe this is a "
                   "separate charge, please send a new invoice with its own number and the supporting delivery "
                   f"details.\n\n{sign_off(company_name)}")
        else:
            head = f"Sent back: {inv} from {vend} has errors the vendor must fix."
            nxt = "Email the vendor for a corrected invoice (draft below). Nothing is paid until it arrives."
            msg = (f"Subject: Correction needed on {inv}\n\nHello {vend} team,\n\nWe can't process {inv} as issued: {why} "
                   f"Please send a corrected invoice with the same PO reference.\n\n{sign_off(company_name)}")
        return head, nxt, msg

    # REVIEW
    main = [c for c in acts if c["action"] == "REVIEW"]
    first = main[0]["message"].split(". ")[0].rstrip(".")
    # a name ending in "Inc." already ends the sentence
    head = f"Needs review: {inv} from {vend if vend.endswith('.') else vend + '.'} {first}."
    # only the over-billing failure carries over_by/remaining; "no subtotal read" is also an amount check
    over = next((c for c in main if c["id"] == "amount" and "over_by" in c["data"]), None)
    if over:
        d = over["data"]
        nxt = (f"Options for the AP lead: (a) approve {usd(d['remaining'])} now (what's left on {po['po_number']}) and "
               f"hold {usd(d['over_by'])}; (b) ask procurement to amend the PO by {usd(d['over_by'])}; or (c) reject and ask "
               "the vendor to re-bill within the PO.")
    elif any(c["id"] == "po" for c in main):
        nxt = "Pick the right PO from the candidates shown, or ask the vendor which PO this bills against."
    else:
        nxt = "Review the flagged items below, then approve or send back."
    return head, nxt, None
