"""The accuracy evaluation: 14 labelled samples, scored per decision and per field, per reader."""
import json

import pytest

from engine import evaluate, shared
from engine.ai.base import AIQuotaError

from conftest import EXPECTED, golden, requires_tesseract


def scores(got_overrides=None, golden_overrides=None):
    want = {**golden("01_litware_clean_po_match.pdf"), **(golden_overrides or {})}
    got = {**golden("01_litware_clean_po_match.pdf"), **(got_overrides or {})}
    return evaluate.score_fields(got, want)


def test_score_fields_covers_the_15_fields():
    result = scores()
    assert set(result) == set(evaluate.FIELD_NAMES) and len(result) == 15
    assert all(result.values())


def test_amounts_count_as_right_within_five_cents():
    assert scores({"total": 842467.50})["total"]            # printed total $842,467.46
    assert not scores({"total": 842467.56})["total"]
    assert not scores({"subtotal": None})["subtotal"]


def test_vendor_name_ignores_case_and_punctuation():
    assert scores({"vendor_name": "LITWARE INC"})["vendor_name"]
    assert not scores({"vendor_name": "Litware"})["vendor_name"]


def test_po_number_is_compared_after_normalising_and_null_equals_null():
    assert scores({"po_number": "PO/2026/2061"})["po_number"]
    assert scores({"po_number": None}, {"po_number": None})["po_number"]
    assert not scores({"po_number": None})["po_number"]


def test_invoice_number_must_match_exactly():
    assert not scores({"invoice_number": "LIT-2026-278"})["invoice_number"]


def test_line_items_are_scored_by_count_and_flags_by_value():
    assert not scores({"line_items": []})["line_items"]
    assert scores({"bank_change_notice": None})["bank_change_notice"]      # missing flag = not printed
    assert not scores({"tax_inclusive": True})["tax_inclusive"]


def test_golden_fields_through_the_pipeline_give_14_of_14():
    ev = evaluate.evaluate(None, inject_golden=True)
    s = ev["summary"]
    assert (s["correct_core"], s["n_core"], s["correct_unseen"], s["n_unseen"]) == (10, 10, 4, 4)
    assert (s["correct_total"], s["n_total"], s["false_approvals"]) == (14, 14, 0)
    assert s["field_accuracy"] == pytest.approx(1.0)
    assert shared.latest_eval("none") is None                  # a test hook: never saved as the rules reader's score


@requires_tesseract
def test_rules_reader_scores_12_of_14_with_no_false_approvals():
    ev = evaluate.evaluate(None)
    s = ev["summary"]
    assert (s["correct_total"], s["false_approvals"]) == (12, 0)
    assert {r["file"]: r["actual"] for r in ev["results"]} == \
        {file: r["expected_decision_rules_only"] for file, r in EXPECTED.items()}
    assert s["cost_per_invoice"] is None
    assert shared.latest_eval("none")["correct_total"] == 12


def test_ai_reader_evaluation_is_saved_with_time_tokens_and_cost(fake_model):
    ev = evaluate.evaluate("fake")
    s = ev["summary"]
    assert_perfect_reader_score(ev)
    assert (s["input_tokens_per_invoice"], s["output_tokens_per_invoice"]) == (1500, 300)
    assert s["cost_per_invoice"] == pytest.approx(1500 * 0.10 / 1e6 + 300 * 0.50 / 1e6)
    assert s["cost_per_1000"] == pytest.approx(s["cost_per_invoice"] * 1000)
    assert s["median_seconds"] >= 0 and s["max_seconds"] >= s["median_seconds"]
    saved = shared.latest_eval("fake")
    assert saved["correct_total"] == s["correct_total"]
    assert evaluate.history()[0]["reader"] == "fake"


def test_cached_evaluation_still_reports_the_cost_of_a_real_read(fake_model):
    evaluate.evaluate("fake")
    again = evaluate.evaluate("fake", allow_cache=True)
    assert again["summary"]["cost_per_invoice"] > 0
    assert sum(len(r.requests) for r in fake_model["readers"]) == 14     # second run came from the cache


def test_rate_limits_wait_and_retry_instead_of_falling_back(fake_model, monkeypatch):
    waits = []

    def fake_sleep(seconds):          # the first read is rate-limited; after the wait the provider recovers
        waits.append(seconds)
        fake_model["error"] = None

    fake_model["error"] = AIQuotaError("429 rate limited")
    monkeypatch.setattr(evaluate.time, "sleep", fake_sleep)
    ev = evaluate.evaluate("fake")
    assert waits == [evaluate.RATE_LIMIT_WAITS[0]]
    assert ev["summary"]["ai_fallbacks"] == 0
    assert_perfect_reader_score(ev)


def test_an_evaluation_where_the_ai_fell_back_is_not_saved_as_the_models_score(fake_model):
    from engine.ai.base import AIReadError

    fake_model["error"] = AIReadError("401 invalid key")          # every read falls back to the rules reader
    ev = evaluate.evaluate("fake")
    assert ev["summary"]["ai_fallbacks"] == 14
    assert not ev["saved"] and "fell back" in ev["not_saved"]
    assert shared.latest_eval("fake") is None                     # no badge, no headline from rules-reader results
    assert "fell back" in evaluate.plain_english([ev])


def test_a_fallback_warning_names_the_reason_so_the_owner_can_fix_it(fake_model):
    # The reason (a bad key, a wrong model id, a used-up quota) is otherwise only visible on Process invoice,
    # where an untested model can't be picked.
    from engine.ai.base import AIReadError

    fake_model["error"] = AIReadError("401 invalid key")
    ev = evaluate.evaluate("fake")
    assert "401 invalid key" in ev["not_saved"]


def helper_answers(request):
    """The fake model's answers to the AI helpers: a PO suggestion, or an email with no figures in it."""
    if request.schema_name == "po_suggestion":
        return json.dumps({"po_number": "PO-2026-0030", "reason": "Same USB flash drives; amount equals the balance."})
    return json.dumps({"subject": "About your invoice", "body": "Hello, please send a corrected invoice. Thanks"})


def test_ai_helpers_are_scored_as_extra_checks(fake_model):
    fake_model["assist"] = helper_answers
    ev = evaluate.evaluate("fake", assist=True)
    s = ev["summary"]
    assert (s["drafts_passed"], s["drafts_made"]) == (4, 4)          # 04 over PO, 05 duplicate, 08 tax, 13 no number
    assert (s["suggestions_correct"], s["suggestions_made"]) == (1, 1)  # sample 11 as the rules reader reads it
    row = evaluate.table_rows([ev])[0]
    assert (row["Email drafts"], row["PO suggestions"]) == ("4/4 passed", "1/1 correct")


def test_a_draft_that_invents_an_amount_counts_as_made_but_not_passed(fake_model):
    fake_model["assist"] = lambda request: (json.dumps({"subject": "Invoice", "body": "We will pay $9,999."})
                                            if request.schema_name == "vendor_email" else helper_answers(request))
    s = evaluate.evaluate("fake", assist=True)["summary"]
    assert (s["drafts_passed"], s["drafts_made"]) == (0, 4)


def test_ai_helpers_are_not_run_unless_asked_or_without_ai(fake_model):
    ev = evaluate.evaluate("fake")
    assert ev["summary"]["drafts_made"] is None and evaluate.table_rows([ev])[0]["Email drafts"] == "Not run"
    rules = evaluate.evaluate(None, inject_golden=True, assist=True)
    assert evaluate.table_rows([rules])[0]["PO suggestions"] == "No AI"


def test_progress_is_reported_per_invoice():
    seen = []
    evaluate.evaluate(None, inject_golden=True, on_progress=lambda done, total, file: seen.append((done, total)))
    assert seen[0] == (0, 14) and seen[-1] == (13, 14)


def assert_perfect_reader_score(ev):
    """A reader that returns the printed values: every familiar invoice right and no false approvals. Sample 12
    (phone photo) may go to REVIEW instead of APPROVE: where Tesseract misreads its invoice number and total
    (5.4 does), the rules reader's cross-check sees a disagreement and asks a person (SPEC §3). That is safe."""
    s = ev["summary"]
    assert (s["correct_core"], s["false_approvals"]) == (10, 0)
    misses = {r["file"]: r["actual"] for r in ev["results"] if not r["correct"]}
    assert misses in ({}, {"12_graphic_design_phone_photo.pdf": "REVIEW"})


def summary(**kw):
    base = {"n_core": 9, "n_unseen": 4, "n_total": 13, "correct_core": 9, "correct_unseen": 4, "correct_total": 13,
            "false_approvals": 0, "cost_per_invoice": None, "misses_to_person": 0}
    return {**base, **kw}


def test_plain_english_uses_the_measured_numbers():
    evals = [{"reader": "none", "label": "Rules + OCR", "summary": summary(correct_unseen=1, correct_total=10,
                                                                            misses_to_person=3)},
             {"reader": "claude-haiku", "label": "Claude Haiku 5.5", "summary": summary(cost_per_invoice=0.00081)}]
    assert evaluate.plain_english(evals) == (
        "Rules alone handle all 9 familiar invoices but send 3 of the 4 unfamiliar ones for review. "
        "Claude Haiku 5.5 reads all 13 correctly at about $0.00081 per invoice.")


def test_plain_english_calls_out_false_approvals():
    evals = [{"reader": "x", "label": "Model X", "summary": summary(correct_total=11, false_approvals=1,
                                                                    misses_to_person=1, cost_per_invoice=0.002)}]
    assert evaluate.plain_english(evals) == (
        "Model X gets 11 of 13 right at about $0.002 per invoice, but approved 1 invoice it should not have.")
