"""Dashboard figures for a workspace (SPEC 8): counts, rupee values, AI spend and the hours-saved estimate."""
import pytest

from engine import kpis, queue
from engine.pipeline import run

from conftest import TODAY, golden, pdf


def process(db, file, **changes):
    return run(pdf(file), file, db=db, today=TODAY, fields_override={**golden(file), **changes})


def test_an_empty_workspace_has_zero_everything(fresh_db):
    k = kpis.workspace_kpis(fresh_db)
    assert k["processed"] == 0 and k["auto_approved_pct"] is None and k["hours_saved"] == 0


def test_kpis_count_decisions_and_rupee_values(fresh_db):
    process(fresh_db, "01_apex_clean_po_match.pdf")                         # APPROVE  2,95,000
    process(fresh_db, "03_brightline_partial_bill.pdf")                     # APPROVE  1,41,600
    process(fresh_db, "05_apex_scanned_duplicate.pdf")                      # REJECT duplicate 1,18,000
    held = process(fresh_db, "07_evergreen_bank_changed.pdf")               # HOLD     1,71,100
    review = process(fresh_db, "04_brightline_over_billing.pdf")            # REVIEW   2,24,200
    k = kpis.workspace_kpis(fresh_db)
    assert (k["processed"], k["auto_approved"], k["open_in_queue"]) == (5, 2, 3)
    assert k["auto_approved_pct"] == pytest.approx(0.4)
    assert k["approved_value"] == pytest.approx(295000 + 141600)
    assert k["blocked_by_hold"] == pytest.approx(held["fields"]["total"])
    assert k["duplicates_prevented"] == pytest.approx(golden("05_apex_scanned_duplicate.pdf")["total"])

    queue.resolve(fresh_db, review["run_id"], "approve_partial", "Approve what is left on the PO")
    queue.resolve(fresh_db, held["run_id"], "release", "Called the vendor on the master number", confirmed_call=True)
    k = kpis.workspace_kpis(fresh_db)
    partial = 40000 * 1.18                                                  # what was left on PO-2026-0150, with GST
    assert k["approved_value"] == pytest.approx(295000 + 141600 + partial + held["fields"]["total"])
    assert k["blocked_by_hold"] == 0                                        # released after the call
    assert k["open_in_queue"] == 1                                         # the duplicate's email is still to send


def test_hours_saved_is_auto_approvals_times_the_minutes_a_person_would_spend(fresh_db):
    process(fresh_db, "01_apex_clean_po_match.pdf")
    process(fresh_db, "02_cobalt_services_multiline.pdf")
    assert kpis.workspace_kpis(fresh_db)["hours_saved"] == pytest.approx(2 * 6 / 60)
    assert kpis.workspace_kpis(fresh_db, minutes_per_invoice=15)["hours_saved"] == pytest.approx(0.5)


def test_ai_spend_adds_up_fresh_reads_only(fresh_db, fake_model):
    file = "01_apex_clean_po_match.pdf"
    first = run(pdf(file), file, db=fresh_db, model_id="fake", today=TODAY)
    run(pdf(file), file, db=fresh_db, model_id="fake", today=TODAY)         # cached: costs nothing
    assert first["ai"]["cost_usd"] > 0
    assert kpis.workspace_kpis(fresh_db)["ai_spend_usd"] == pytest.approx(first["ai"]["cost_usd"])
