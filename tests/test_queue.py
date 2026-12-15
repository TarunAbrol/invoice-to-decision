"""The work queue: REVIEW, HOLD and unsent-REJECT runs wait for a person, who resolves them with a reason."""
import sqlite3

import pytest

from engine import queue, store, teams
from engine.db import Tenant
from engine.pipeline import run

from conftest import TODAY, golden, pdf

FILES = {"01": "01_litware_clean_po_match.pdf", "03": "03_northwind_cars_partial_bill.pdf",
         "04": "04_northwind_cars_over_billing.pdf", "05": "05_litware_scanned_duplicate.pdf",
         "07": "07_northwind_cars_bank_changed.pdf", "13": "13_adatum_missing_number.pdf"}


def process(db, key):
    file = FILES[key]
    return run(pdf(file), file, db=db, today=TODAY, fields_override=golden(file))


def item(db, run_id):
    return next(i for i in queue.open_items(db) if i["run_id"] == run_id)


def po_remaining(db, po_number):
    po = next(p for p in store.purchase_orders(db) if p["po_number"] == po_number)
    return po["amount_ex_tax"] - po["invoiced_to_date"]


def test_partial_approval_uses_up_the_rest_of_the_po(fresh_db):
    """SPEC §6 check: process 03 then 04, approve partial on 04 -> PO-2026-0015 has nothing left."""
    assert process(fresh_db, "03")["decision"] == "APPROVE"
    r04 = process(fresh_db, "04")
    assert r04["decision"] == "REVIEW"
    left_before = po_remaining(fresh_db, "PO-2026-0015")
    assert "approve_partial" in item(fresh_db, r04["run_id"])["actions"]

    done = queue.resolve(fresh_db, r04["run_id"], "approve_partial", "Pay what the PO still covers")
    assert po_remaining(fresh_db, "PO-2026-0015") == pytest.approx(0)
    row = store.ledger(fresh_db)[-1]
    assert row["status"] == "Approved (partial)"
    assert row["subtotal"] == pytest.approx(left_before)
    assert "held" in row["note"] and "Pay what the PO still covers" in row["note"]
    assert done["amount"] == pytest.approx(row["total"])
    assert all(i["run_id"] != r04["run_id"] for i in queue.open_items(fresh_db))


def test_approve_adds_a_ledger_row_with_the_reviewers_reason(fresh_db):
    r = process(fresh_db, "13")
    queue.resolve(fresh_db, r["run_id"], "approve", "Vendor confirmed the number by phone")
    row = store.ledger(fresh_db)[-1]
    assert (row["status"], row["source_run"]) == ("Approved", r["run_id"])
    assert row["note"] == "Approved by reviewer: Vendor confirmed the number by phone"


@pytest.mark.parametrize("reason", ["", "ok", "  ok  ", "four", None])
def test_reason_must_be_at_least_5_characters(fresh_db, reason):
    r = process(fresh_db, "13")
    ledger_before = len(store.ledger(fresh_db))
    with pytest.raises(ValueError, match="5 characters"):
        queue.resolve(fresh_db, r["run_id"], "approve", reason)
    assert len(store.ledger(fresh_db)) == ledger_before
    assert item(fresh_db, r["run_id"])["resolutions"] == []


def test_release_needs_the_call_confirmation(fresh_db):
    r = process(fresh_db, "07")
    assert r["decision"] == "HOLD"
    with pytest.raises(ValueError, match="called the vendor"):
        queue.resolve(fresh_db, r["run_id"], "release", "Bank change looks fine")
    assert item(fresh_db, r["run_id"])["resolutions"] == []
    queue.resolve(fresh_db, r["run_id"], "release", "Spoke to accounts, change is genuine", confirmed_call=True)
    row = store.ledger(fresh_db)[-1]
    assert row["status"] == "Approved" and "called the vendor" in row["note"]


def test_keep_hold_logs_the_reason_and_leaves_the_item_open(fresh_db):
    r = process(fresh_db, "07")
    queue.resolve(fresh_db, r["run_id"], "keep_hold", "Waiting for the vendor to call back")
    still_open = item(fresh_db, r["run_id"])
    assert [x["action"] for x in still_open["resolutions"]] == ["keep_hold"]


def test_resolve_twice_is_refused(fresh_db):
    r = process(fresh_db, "13")
    queue.resolve(fresh_db, r["run_id"], "approve", "Checked with the vendor")
    ledger_after_first = len(store.ledger(fresh_db))
    with pytest.raises(ValueError, match="already been resolved"):
        queue.resolve(fresh_db, r["run_id"], "approve", "Checked with the vendor")   # a double-submitted form
    assert len(store.ledger(fresh_db)) == ledger_after_first
    assert len(store.resolutions(fresh_db, r["run_id"])) == 1


def test_actions_depend_on_the_decision(fresh_db):
    held, rejected, review = process(fresh_db, "07"), process(fresh_db, "05"), process(fresh_db, "13")
    assert rejected["decision"] == "REJECT"
    assert item(fresh_db, held["run_id"])["actions"] == ["keep_hold", "release", "reject_fraud"]
    assert item(fresh_db, rejected["run_id"])["actions"] == ["mark_email_sent"]
    assert item(fresh_db, review["run_id"])["actions"] == ["approve", "reject"]   # no over-billing: no partial
    with pytest.raises(ValueError, match="isn't available"):
        queue.resolve(fresh_db, rejected["run_id"], "approve", "Looks fine to me")


def test_mark_email_sent_closes_a_reject(fresh_db):
    r = process(fresh_db, "05")
    queue.resolve(fresh_db, r["run_id"], "mark_email_sent", "Emailed accounts@apex")
    assert queue.open_items(fresh_db) == []
    assert store.resolutions(fresh_db, r["run_id"])[0]["amount"] is None


def test_approved_runs_never_enter_the_queue(fresh_db):
    process(fresh_db, "01")
    assert queue.open_items(fresh_db) == []
    assert store.runs(fresh_db)[0]["queue_status"] == "none"


def test_queue_counts_per_decision(fresh_db):
    for key in ("05", "07", "13"):
        process(fresh_db, key)
    assert queue.counts(queue.open_items(fresh_db)) == {"REVIEW": 1, "HOLD": 1, "REJECT": 1}


def test_unknown_run_is_refused(fresh_db):
    with pytest.raises(ValueError, match="No such run"):
        queue.resolve(fresh_db, 999, "approve", "Checked with the vendor")


def test_a_workspace_from_before_the_queue_is_upgraded(tmp_path):
    db = tmp_path / "old.db"
    with sqlite3.connect(db) as c:
        c.executescript(store.SCHEMA.replace("ai_latency_ms INTEGER, queue_status TEXT DEFAULT 'none'",
                                             "ai_latency_ms INTEGER").replace("resolutions", "old_unused"))
        c.execute("INSERT INTO vendors (vendor_id) VALUES ('V001')")
    store.ensure(db)
    columns = {r["name"] for r in store.q(db, "PRAGMA table_info(runs)")}
    assert "queue_status" in columns
    assert store.resolutions(db, 1) == []


def test_a_racing_second_submit_is_refused_by_the_database(fresh_db, monkeypatch):
    """Two submits that both read the item as open: only the first may close it, and the second adds nothing."""
    r = process(fresh_db, "13")
    stale = dict(queue._run(fresh_db, r["run_id"]))          # what the second submit read before the first landed
    queue.resolve(fresh_db, r["run_id"], "approve", "First reviewer approves")
    ledger_after_first = len(store.ledger(fresh_db))
    monkeypatch.setattr(queue, "_run", lambda db, run_id: stale)
    with pytest.raises(ValueError, match="already been resolved"):
        queue.resolve(fresh_db, r["run_id"], "approve", "Second reviewer approves")
    assert len(store.ledger(fresh_db)) == ledger_after_first
    assert len(store.resolutions(fresh_db, r["run_id"])) == 1


def ledger_rows_for(db, invoice_number):
    return [r for r in store.ledger(db) if r["invoice_number"] == invoice_number]


def test_the_same_invoice_cant_be_released_twice_from_the_queue(fresh_db):
    first, second = process(fresh_db, "07"), process(fresh_db, "07")      # processed twice before either was resolved
    queue.resolve(fresh_db, first["run_id"], "release", "Called the vendor on the master number", confirmed_call=True)
    with pytest.raises(ValueError, match="already in the ledger"):
        queue.resolve(fresh_db, second["run_id"], "release", "Called the vendor on the master number",
                      confirmed_call=True)
    assert len(ledger_rows_for(fresh_db, "NEC-2026-0004")) == 1             # paid once
    assert item(fresh_db, second["run_id"])["resolutions"] == []            # still open: reject it as a duplicate


def test_the_same_invoice_cant_be_approved_twice_from_the_queue(fresh_db):
    first, second = process(fresh_db, "13"), process(fresh_db, "13")      # no invoice number: REVIEW twice
    queue.resolve(fresh_db, first["run_id"], "approve", "Vendor confirmed the invoice by phone")
    with pytest.raises(ValueError, match="already in the ledger"):
        queue.resolve(fresh_db, second["run_id"], "approve", "Vendor confirmed the invoice by phone")
    assert len([r for r in store.ledger(fresh_db) if r["source_run"] in (first["run_id"], second["run_id"])]) == 1
    queue.resolve(fresh_db, second["run_id"], "reject", "Duplicate of the one approved earlier")   # still possible


def test_every_action_records_who(fresh_db):
    file = "04_northwind_cars_over_billing.pdf"
    r = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override=golden(file))
    assert store.runs(fresh_db)[-1]["actor_name"] == "You"                 # a local workspace is one person
    [item] = queue.open_items(fresh_db)
    assert item["processed_by"] == "You"
    queue.resolve(fresh_db, r["run_id"], "note", "Asked the buyer about it")
    queue.resolve(fresh_db, r["run_id"], "reject", "Over the PO, sent back")
    assert [(x["action"], x["actor_name"]) for x in store.resolutions(fresh_db, r["run_id"])] == \
        [("note", "You"), ("reject", "You")]


def test_a_signed_in_person_is_recorded_by_name():
    assert teams.who(Tenant("x", "Asha Rao", "clerk")) == "Asha Rao"
