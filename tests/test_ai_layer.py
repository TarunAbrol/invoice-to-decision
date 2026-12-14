"""The provider-agnostic AI reader (SPEC section 4.6), exercised with the fake provider: no network, no keys."""
import io
import json

import pytest
from PIL import Image

from engine.ai import catalogue, limits
from engine.ai.base import AIQuotaError, AIReadError, choose_input_mode
from engine.ai.reader import read_with_ai
from engine.ai.schema import InvoiceFields, invoice_json_schema
from engine.pipeline import run

from conftest import TODAY, fake_spec, golden, pdf

INVOICE_01 = "01_litware_clean_po_match.pdf"
QUOTA_NOTICE = "Fake reader is busy or out of today's free quota. Used the rules reader; try another model."


def valid_json(file=INVOICE_01):
    return json.dumps(InvoiceFields.model_validate(golden(file)).model_dump())


def checks_by_id(result):
    return {c["id"]: c for c in result["checks"]}


# ---------- the schema ----------
def test_invoice_fields_normalises_loose_values():
    f = InvoiceFields.model_validate({
        "total": "1,20,000", "subtotal": "Rs. 1,00,000.00", "invoice_date": "04/12/2026",
        "tax_lines": [{"type": "CGST", "rate": 9, "amount": "9,000"}], "vendor_gstin": "29 AAECA 7731B1ZW",
        "po_number": "N/A", "tax_inclusive": False, "bank_change_notice": False, "line_items": []})
    assert (f.total, f.subtotal, f.invoice_date) == (120000.0, 100000.0, "2026-12-04")
    assert (f.tax_lines[0].rate, f.tax_lines[0].amount) == (0.09, 9000.0)
    assert f.vendor_gstin == "29AAECA7731B1ZW"
    assert f.po_number is None


def test_json_schema_matches_the_model_and_is_strict():
    schema = invoice_json_schema()
    assert set(schema["properties"]) == set(InvoiceFields.model_fields)
    assert set(schema["required"]) == set(InvoiceFields.model_fields)

    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for v in node.values():
                yield from objects(v)
        elif isinstance(node, list):
            for v in node:
                yield from objects(v)
    assert all(o.get("additionalProperties") is False for o in objects(schema))


# ---------- what each model is sent ----------
def test_input_mode_follows_model_capabilities():
    assert choose_input_mode(fake_spec(pdf_input=True), has_text=False) == "pdf"
    assert choose_input_mode(fake_spec(pdf_input=False, image_input=True), has_text=False) == "images"
    assert choose_input_mode(fake_spec(pdf_input=False, image_input=False), has_text=True) == "text"
    with pytest.raises(AIReadError):
        choose_input_mode(fake_spec(pdf_input=False, image_input=False), has_text=False)


def test_image_models_get_at_most_two_small_pages(fake_model):
    fake_model["spec"] = fake_spec(pdf_input=False, image_input=True)
    result = read_with_ai("fake", pdf(INVOICE_01), [], "some text")
    assert result.input_mode == "images"
    request = fake_model["readers"][0].requests[0]
    assert 1 <= len(request.images) <= 2
    assert all(max(Image.open(io.BytesIO(png)).size) <= 1600 for png in request.images)
    assert "some text" in request.prompt


# ---------- validation and repair ----------
def test_invalid_output_gets_one_repair_request(fake_model):
    fake_model["replies"] = ["this is not json", valid_json()]
    result = read_with_ai("fake", pdf(INVOICE_01), [], "")
    assert result.fields.invoice_number == "LIT/2026/0203"
    reader = fake_model["readers"][0]
    assert len(reader.requests) == 2
    assert reader.repair_notes[1].startswith("Your output failed validation:")
    assert reader.repair_notes[1].endswith("Return corrected JSON only.")


def test_invalid_output_twice_raises_read_error(fake_model):
    fake_model["replies"] = ["{broken", "{still broken"]
    with pytest.raises(AIReadError):
        read_with_ai("fake", pdf(INVOICE_01), [], "")


# ---------- end to end through the pipeline ----------
def test_ai_reader_end_to_end(fresh_db, fake_model):
    r = run(pdf(INVOICE_01), INVOICE_01, db=fresh_db, model_id="fake", today=TODAY)
    assert r["decision"] == "APPROVE"
    assert r["fields"]["source"] == "ai"
    assert checks_by_id(r)["consensus"]["outcome"] == "pass"
    ai = r["ai"]
    assert (ai["model_id"], ai["input_mode"], ai["cached"]) == ("fake", "pdf", False)
    assert ai["cost_usd"] == pytest.approx(catalogue.cost_usd(ai_usage(ai), fake_model["spec"]))


def ai_usage(ai):
    from engine.ai.base import Usage
    return Usage(ai["input_tokens"], ai["output_tokens"])


def test_unseen_layout_approves_when_rules_reader_finds_nothing_to_compare(fresh_db, fake_model):
    # Sample 10: the rules reader can't find the number or total, so those are unconfirmed, not disagreements.
    r = run(pdf("10_contoso_new_layout.pdf"), "10.pdf", db=fresh_db, model_id="fake", today=TODAY)
    assert r["decision"] == "APPROVE"
    consensus = checks_by_id(r)["consensus"]
    assert (consensus["outcome"], consensus["action"]) == ("info", None)
    assert consensus["message"].startswith("Rules reader could not confirm:")


def test_bad_ai_output_falls_back_to_rules_with_a_warning(fresh_db, fake_model):
    fake_model["replies"] = ["{broken", "{still broken"]
    r = run(pdf(INVOICE_01), INVOICE_01, db=fresh_db, model_id="fake", today=TODAY)
    assert r["fields"]["source"] == "rules"
    assert checks_by_id(r)["ai"]["outcome"] == "warn"
    assert r["decision"] == "APPROVE"  # the rules reader handles this sample on its own


def test_quota_error_falls_back_with_plain_notice(fresh_db, fake_model):
    fake_model["error"] = AIQuotaError("429 Too Many Requests")
    r = run(pdf(INVOICE_01), INVOICE_01, db=fresh_db, model_id="fake", today=TODAY)
    assert checks_by_id(r)["ai"]["message"] == QUOTA_NOTICE
    assert r["fields"]["source"] == "rules"


def test_three_quota_errors_hide_the_model_for_the_day(fresh_db, fake_model):
    fake_model["error"] = AIQuotaError("429")
    for _ in range(3):
        run(pdf(INVOICE_01), INVOICE_01, db=fresh_db, model_id="fake", today=TODAY, fresh=True)
    assert limits.hidden_today("fake")
    assert catalogue.listed_models() == []


# ---------- cache and limits ----------
def test_second_read_comes_from_the_cache(fake_model):
    first = read_with_ai("fake", pdf(INVOICE_01), [], "")
    second = read_with_ai("fake", pdf(INVOICE_01), [], "")
    assert (first.cached, second.cached) == (False, True)
    assert second.created_at
    assert second.fields == first.fields
    assert sum(len(r.requests) for r in fake_model["readers"]) == 1


def test_fresh_read_skips_the_cache(fake_model):
    read_with_ai("fake", pdf(INVOICE_01), [], "")
    again = read_with_ai("fake", pdf(INVOICE_01), [], "", fresh=True)
    assert not again.cached
    assert sum(len(r.requests) for r in fake_model["readers"]) == 2


def test_daily_limit_falls_back_to_rules(fresh_db, fake_model, monkeypatch):
    monkeypatch.setenv("AI_DAILY_LIMIT", "0")
    r = run(pdf(INVOICE_01), INVOICE_01, db=fresh_db, model_id="fake", today=TODAY)
    assert checks_by_id(r)["ai"]["message"] == "Daily AI limit reached; used the rules reader."
    assert r["fields"]["source"] == "rules"


def test_cached_reads_do_not_count_against_the_daily_limit(fake_model, monkeypatch):
    monkeypatch.setenv("AI_DAILY_LIMIT", "1")
    read_with_ai("fake", pdf(INVOICE_01), [], "")
    assert read_with_ai("fake", pdf(INVOICE_01), [], "").cached


def test_quota_notice_is_on_the_result_for_the_interface(fresh_db, fake_model):
    from engine.ai.base import AIQuotaError

    fake_model["error"] = AIQuotaError("429")
    r = run(pdf(INVOICE_01), INVOICE_01, db=fresh_db, model_id="fake", today=TODAY)
    assert r["ai_notice"] == "Fake reader is busy or out of today's free quota. Used the rules reader; try another model."
