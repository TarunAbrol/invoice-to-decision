"""AI helpers (SPEC 4.7): vendor email drafts that are fact-checked, and PO suggestions the rules must accept."""
import json

import pytest

from engine import queue, store
from engine.ai import assist
from engine.ai.base import AIReadError
from engine.pipeline import run

from conftest import TODAY, golden, pdf

S04, S08, S11, S13 = ("04_northwind_cars_over_billing.pdf", "08_fabrikam_tax_error.pdf",
                      "11_phone_company_bundled_implied_po.pdf", "13_adatum_missing_number.pdf")


def golden_run(db, file, **changes):
    """Process a sample from its printed values (optionally changed), so the decision doesn't depend on OCR."""
    return run(pdf(file), file, db=db, today=TODAY, fields_override={**golden(file), **changes})


def rules_run(db, file):
    """Process a sample with the rules reader only (reader None)."""
    return run(pdf(file), file, db=db, today=TODAY)


def email_reply(subject, body):
    return json.dumps({"subject": subject, "body": body})


def open_pos(db, vendor_id):
    return [p for p in store.purchase_orders(db) if p["vendor_id"] == vendor_id and p["status"] == "Open"]


def suggest_for(db, result):
    vendor = {"vendor_id": result["vendor_id"], "vendor_name": result["vendor_name"]}
    return assist.suggest_po("fake", result["fields"], vendor, open_pos(db, result["vendor_id"]))


# ---------------- which invoices need the vendor, and the template email ----------------
def test_invoices_that_need_the_vendor(fresh_db):
    golden_run(fresh_db, "03_northwind_cars_partial_bill.pdf")
    assert assist.vendor_reason(golden_run(fresh_db, S04)) == "over_billing"
    assert assist.vendor_reason(golden_run(fresh_db, S08)) == "correction"
    assert assist.vendor_reason(golden_run(fresh_db, S13)) == "missing_number"
    assert assist.vendor_reason(rules_run(fresh_db, S11)) == "po_unclear"
    assert assist.vendor_reason(golden_run(fresh_db, "01_litware_clean_po_match.pdf")) is None      # approved
    assert assist.vendor_reason(golden_run(fresh_db, "07_northwind_cars_bank_changed.pdf")) is None   # fraud hold: call, don't email
    not_us = golden_run(fresh_db, "02_fabrikam_multiline_services.pdf", bill_to=None)   # our own problem to check
    assert not_us["decision"] == "REVIEW" and assist.vendor_reason(not_us) is None


def test_template_emails_ask_for_exactly_what_is_needed(fresh_db):
    golden_run(fresh_db, "03_northwind_cars_partial_bill.pdf")
    over = assist.template_email(golden_run(fresh_db, S04))
    assert "PO-2026-0015" in over and "$1,550.00" in over and "$3,410.00" in over
    missing = assist.template_email(golden_run(fresh_db, S13))
    assert "invoice number" in missing and "2026-12-10" in missing
    unclear = assist.template_email(rules_run(fresh_db, S11))
    assert "TPC-2026-0001" in unclear and "purchase order" in unclear
    reject = golden_run(fresh_db, S08)
    assert assist.template_email(reject) == reject["message"]       # REJECT keeps the pipeline's own draft


def test_facts_hold_only_what_the_email_needs(fresh_db):
    golden_run(fresh_db, "03_northwind_cars_partial_bill.pdf")
    facts = assist.email_facts(golden_run(fresh_db, S04))
    assert facts["vendor"] == "Northwind Electric Cars" and facts["invoice_number"] == "NEC-2026-0003"
    assert facts["po_number"] == "PO-2026-0015"
    assert facts["amounts"]["over_by"] == "$3,410.00" and facts["amounts"]["left_on_po"] == "$1,550.00"
    assert any("over by $3,410.00" in issue for issue in facts["issues"])
    assert "bank_account" not in json.dumps(facts) and "line_items" not in facts


# ---------------- the fact check ----------------
FACTS_04 = {"vendor": "Northwind Electric Cars", "invoice_number": "NEC-2026-0003", "po_number": "PO-2026-0015",
            "amounts": {"subtotal": "$4,960.00", "total": "$5,704.00", "over_by": "$310.00",
                        "left_on_po": "$4,650.00"},
            "issues": ["This invoice ($4,960.00) takes PO-2026-0015 to $13,635.00 against a PO value of "
                       "$13,325.00."]}


def test_fact_check_accepts_amounts_and_numbers_from_the_facts():
    draft = ("Subject: NEC-2026-0003 is over the PO\n\nYour invoice nec 2026 0003 bills $4,960 against PO 2026/15, "
             "but only US$4,650.00 is left (over by 310 dollars). The PO value is USD 13,325. Dated 7-Dec-2026, "
             "2026-12-07 or 12/07/2026; reply within 7 days.")
    assert assist.fact_check(draft, FACTS_04) == []


def test_fact_check_flags_invented_amounts_and_numbers():
    draft = "Please pay $25,000 for invoice NEC-2026-0009 under PO-2026-0999 by 1,000.50."
    problems = assist.fact_check(draft, FACTS_04)
    assert problems == ["amount $25,000", "amount 1,000.50", "number NEC-2026-0009", "number PO-2026-0999"]


def test_fact_check_flags_figures_written_as_bare_digits():
    draft = "Please re-issue for 175000 before sales tax. Your invoice 98765 is on hold."
    assert assist.fact_check(draft, FACTS_04) == ["number 175000", "number 98765"]


def test_fact_check_accepts_bare_digits_from_the_facts_and_years():
    draft = "Your invoice 0003 bills 4960 before sales tax; please reply by January 2027 with 3 copies."
    assert assist.fact_check(draft, FACTS_04) == []


# ---------------- drafting with AI ----------------
def test_draft_with_an_invented_amount_is_discarded(fake_model):
    fake_model["replies"] = [email_reply("NEC-2026-0003", "We will pay $1,750 now.")]
    draft = assist.draft_vendor_email("fake", FACTS_04)
    assert draft == {"text": None, "ok": False, "discarded": True, "problems": ["amount $1,750"],
                     "note": "AI draft discarded: it mentioned details not in the invoice."}


def test_a_draft_that_passes_the_fact_check_is_kept(fake_model):
    fake_model["replies"] = [email_reply("NEC-2026-0003 is over its PO", "Only $4,650.00 is left on PO-2026-0015.")]
    draft = assist.draft_vendor_email("fake", FACTS_04)
    assert draft["ok"] and draft["text"] == ("Subject: NEC-2026-0003 is over its PO\n\n"
                                             "Only $4,650.00 is left on PO-2026-0015.")
    assert assist.AI_DRAFT_LABEL == "AI draft: review before sending"


def test_the_model_gets_only_the_facts_not_the_invoice(fake_model):
    fake_model["replies"] = [email_reply("Hello", "Please re-issue the invoice.")]
    assist.draft_vendor_email("fake", FACTS_04)
    request = fake_model["readers"][0].requests[0]
    assert request.input_mode == "text" and request.pdf_bytes is None and request.images == []
    assert request.schema_name == "vendor_email" and "NEC-2026-0003" in request.prompt
    assert "(for example $1,600.00)" in request.prompt and "Rs " not in request.prompt   # dollars, as the facts write them


def test_a_failed_draft_says_why_and_keeps_the_template(fake_model):
    fake_model["error"] = AIReadError("network down")
    draft = assist.draft_vendor_email("fake", FACTS_04)
    assert not draft["ok"] and not draft["discarded"] and draft["note"].startswith("AI draft unavailable")


def test_any_provider_failure_keeps_the_template_and_gives_no_suggestion(fresh_db, fake_model):
    result = rules_run(fresh_db, "11_phone_company_bundled_implied_po.pdf")      # REVIEW: no PO matched
    fake_model["error"] = RuntimeError("unexpected SDK error")              # not one of the AI errors
    draft = assist.draft_vendor_email("fake", FACTS_04)
    assert not draft["ok"] and draft["note"].startswith("AI draft unavailable")
    assert suggest_for(fresh_db, result) is None


def test_without_an_ai_model_there_is_no_draft():
    with pytest.raises(AIReadError):
        assist.draft_vendor_email("no-such-model", FACTS_04)


# ---------------- suggesting a PO ----------------
def test_sample_11_read_by_rules_gets_the_suggestion_po_2026_0030(fresh_db, fake_model):
    result = rules_run(fresh_db, S11)
    assert result["decision"] == "REVIEW" and assist.needs_po(result)
    fake_model["replies"] = [json.dumps({"po_number": "PO-2026-0030",
                                         "reason": "Same USB flash drives; amount equals the PO balance."})]
    suggestion = suggest_for(fresh_db, result)
    assert suggestion == {"po_number": "PO-2026-0030",
                          "reason": "Same USB flash drives; amount equals the PO balance."}
    prompt = fake_model["readers"][0].requests[0].prompt
    assert "PO-2026-0030" in prompt and "$2,376.00" in prompt and "PO-2026-2061" not in prompt  # only this vendor's POs


def test_a_suggestion_for_another_vendors_po_is_dropped(fresh_db, fake_model):
    result = rules_run(fresh_db, S11)
    fake_model["replies"] = [json.dumps({"po_number": "PO-2026-2061", "reason": "Looks similar."})]
    assert suggest_for(fresh_db, result) is None


def test_a_suggestion_that_does_not_fit_the_po_balance_is_dropped(fresh_db, fake_model):
    result = rules_run(fresh_db, S11)
    pos = open_pos(fresh_db, "V012")
    pos[0]["invoiced_to_date"] = 1000              # only $1,376 left: the $2,376 invoice doesn't fit
    fake_model["replies"] = [json.dumps({"po_number": "PO-2026-0030", "reason": "Same items."})]
    vendor = {"vendor_id": "V012", "vendor_name": result["vendor_name"]}
    assert assist.suggest_po("fake", result["fields"], vendor, pos) is None


def test_no_suggestion_when_the_model_says_none(fresh_db, fake_model):
    result = rules_run(fresh_db, S11)
    fake_model["replies"] = [json.dumps({"po_number": "none", "reason": "Nothing fits."})]
    assert suggest_for(fresh_db, result) is None


def test_suggestions_only_for_reviews_caused_by_the_po_alone(fresh_db):
    golden_run(fresh_db, "03_northwind_cars_partial_bill.pdf")
    assert not assist.needs_po(golden_run(fresh_db, S04))                               # PO found, amount over
    both = golden_run(fresh_db, S11, po_number="PO-2026-0999", bill_to=None)           # PO and another problem
    assert both["decision"] == "REVIEW" and not assist.needs_po(both)


# ---------------- accepting a suggestion in the work queue ----------------
def test_accepting_a_suggestion_rechecks_the_po_and_approves(fresh_db):
    result = rules_run(fresh_db, S11)
    assert "accept_suggestion" in queue.allowed_actions(result)
    queue.resolve(fresh_db, result["run_id"], "accept_suggestion", "Checked the PO with procurement",
                  po_number="PO-2026-0030")
    row = store.ledger(fresh_db)[-1]
    assert (row["invoice_number"], row["po_number"], row["status"]) == ("TPC-2026-0001", "PO-2026-0030", "Approved")
    assert "PO-2026-0030" in row["note"]
    po = next(p for p in store.purchase_orders(fresh_db) if p["po_number"] == "PO-2026-0030")
    assert po["invoiced_to_date"] == 2376
    assert queue.open_items(fresh_db) == []
    assert store.resolutions(fresh_db, result["run_id"])[0]["reason"].startswith("PO-2026-0030")


def test_accepting_a_po_that_fails_the_checks_changes_nothing(fresh_db):
    result = rules_run(fresh_db, S11)
    ledger_before = len(store.ledger(fresh_db))
    with pytest.raises(ValueError, match="belongs to another vendor"):
        queue.resolve(fresh_db, result["run_id"], "accept_suggestion", "Looks right", po_number="PO-2026-2061")
    with pytest.raises(ValueError, match="Choose a PO"):
        queue.resolve(fresh_db, result["run_id"], "accept_suggestion", "Looks right")
    assert len(store.ledger(fresh_db)) == ledger_before and len(queue.open_items(fresh_db)) == 1


def test_accept_suggestion_is_not_offered_for_other_reviews(fresh_db):
    golden_run(fresh_db, "03_northwind_cars_partial_bill.pdf")
    over = golden_run(fresh_db, S04)
    assert "accept_suggestion" not in queue.allowed_actions(over)
    with pytest.raises(ValueError, match="isn't available"):
        queue.resolve(fresh_db, over["run_id"], "accept_suggestion", "Use the PO", po_number="PO-2026-0015")
