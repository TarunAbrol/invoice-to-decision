"""The Review page (work queue), driven like a person would: pick an action, give a reason, submit."""
import json

import pytest
from streamlit.testing.v1 import AppTest

from engine import queue, store, workspace
from engine.ai import assist
from engine.pipeline import run

from conftest import ROOT, TODAY, golden, pdf

WS = "queue001"


@pytest.fixture
def held_run(tmp_path, monkeypatch):
    """Sample 07 (changed bank account, HOLD) already processed in workspace WS."""
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    db = workspace.open_workspace(WS)
    file = "07_northwind_cars_bank_changed.pdf"
    r = run(pdf(file), file, db=db, today=TODAY, fields_override=golden(file))
    assert r["decision"] == "HOLD"
    return db, r["run_id"]


@pytest.fixture
def po_review(tmp_path, monkeypatch, fake_model):
    """Sample 11 read by the rules reader (REVIEW: no PO matched) in workspace WS, with the fake AI model
    answering the helpers: it suggests PO-2026-0030 and drafts an email from the facts."""
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    db = workspace.open_workspace(WS)
    file = "11_phone_company_bundled_implied_po.pdf"
    r = run(pdf(file), file, db=db, today=TODAY)
    assert r["decision"] == "REVIEW"

    def answer(request):
        if request.schema_name == "po_suggestion":
            return json.dumps({"po_number": "PO-2026-0030", "reason": "Same USB flash drives; amount equals "
                                                                      "the PO balance."})
        return json.dumps({"subject": "Which PO is TPC-2026-0001 for?",
                           "body": fake_model.get("draft_body", "Please tell us the PO for TPC-2026-0001.")})
    fake_model["assist"] = answer
    return db, r["run_id"], fake_model


def open_app(model_id=None):
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.session_state["workspace_id"] = WS
    if model_id:
        app.session_state["model_id"] = model_id
    app.run()
    app.switch_page("ui/pages/review.py").run()
    return app


def click(app, key):
    next(b for b in app.button if b.key == key).click().run()


def submit(app, run_id):
    next(b for b in app.button if b.key == f"submit-{run_id}").click().run()


def test_queue_tab_shows_the_held_invoice_with_its_actions(held_run):
    _, run_id = held_run
    app = open_app()
    assert not app.exception
    assert [m.value for m in app.metric][:3] == ["1", "0", "0"]                    # on hold, review, rejected
    assert app.radio(key=f"action-{run_id}").options == ["Keep on hold", "Release", "Reject as fraud", "Add note"]


def test_release_from_the_queue_needs_the_call_confirmation(held_run):
    db, run_id = held_run
    app = open_app()
    app.radio(key=f"action-{run_id}").set_value("release")
    app.text_area(key=f"reason-{run_id}").input("Bank letter checked against the master")
    submit(app, run_id)
    assert any("called the vendor" in e.value for e in app.error)
    assert len(queue.open_items(db)) == 1

    app.checkbox(key=f"confirm-{run_id}").check()
    submit(app, run_id)
    assert not app.exception
    assert queue.open_items(db) == []
    assert store.ledger(db)[-1]["source_run"] == run_id
    assert any("Released" in s.value for s in app.success)


def test_short_reason_is_explained_and_nothing_changes(held_run):
    db, run_id = held_run
    app = open_app()
    app.radio(key=f"action-{run_id}").set_value("reject_fraud")
    app.text_area(key=f"reason-{run_id}").input("no")
    submit(app, run_id)
    assert any("5 characters" in e.value for e in app.error)
    assert len(queue.open_items(db)) == 1


def test_accepting_a_suggested_po_from_the_queue(po_review):
    db, run_id, _ = po_review
    app = open_app("fake")
    assert app.radio(key=f"action-{run_id}").options == ["Approve", "Reject", "Add note"]   # nothing to accept yet
    click(app, f"suggest-{run_id}")
    assert any("Suggested: PO-2026-0030. Reason: Same USB flash drives" in i.value for i in app.info)
    app.radio(key=f"action-{run_id}").set_value("accept_suggestion")
    app.text_area(key=f"reason-{run_id}").input("Same items as the flash drive PO")
    submit(app, run_id)
    assert not app.exception
    assert queue.open_items(db) == []
    assert store.ledger(db)[-1]["po_number"] == "PO-2026-0030"
    assert any("suggested PO" in s.value for s in app.success)


def test_a_checked_ai_draft_is_labelled_and_a_bad_one_is_discarded(po_review):
    _, run_id, fake = po_review
    app = open_app("fake")
    click(app, f"qdraft-{run_id}")
    assert any(assist.AI_DRAFT_LABEL in m.value for m in app.markdown)
    assert any("Please tell us the PO for TPC-2026-0001." in c.value for c in app.code)
    fake["draft_body"] = "We have approved $5,000."
    click(app, f"qdraft-{run_id}")
    assert any(assist.DISCARDED_NOTE in i.value for i in app.info)
    assert any("Which purchase order does TPC-2026-0001" in c.value for c in app.code)   # the template stays


def test_without_an_ai_reader_only_the_template_is_offered(po_review):
    db, run_id, _ = po_review
    app = open_app("none")
    keys = {b.key for b in app.button}
    assert f"suggest-{run_id}" not in keys and f"qdraft-{run_id}" not in keys
    app.radio(key=f"action-{run_id}").set_value("reject")
    app.text_area(key=f"reason-{run_id}").input("Vendor must confirm the PO")
    submit(app, run_id)
    assert queue.open_items(db) == []
    assert any("Which purchase order does TPC-2026-0001" in c.value for c in app.code)   # the email to send


def test_reset_forgets_ai_drafts_and_suggestions_so_new_runs_dont_inherit_them(held_run):
    _, run_id = held_run
    app = open_app()
    old = {f"draft-{run_id}-result": {"ok": True, "text": "Dear Fabrikam..."}, f"qdraft-{run_id}-result": {"ok": False},
           f"suggestion-{run_id}": {"po_number": "PO-2026-0030", "reason": "old"}}
    for key, value in old.items():
        app.session_state[key] = value
    app.switch_page("ui/pages/settings.py").run()                  # Reset lives in Settings
    app.button(key="reset_workspace").click().run()
    assert not app.exception
    assert not any(key in app.session_state for key in old)      # run #1 after a reset is a different invoice


def test_the_trail_shows_who_did_what(held_run):
    db, run_id = held_run
    queue.resolve(db, run_id, "note", "Called Northwind about the bank letter")
    app = open_app()
    captions = [c.value for c in app.caption]
    assert any("Processed by You" in c for c in captions)
    assert any("You · Add note: Called Northwind about the bank letter" in c for c in captions)


def _clerk_queue(path):
    from pathlib import Path

    from engine.config import Policy
    from ui.tabs import queue as tab

    class ClerkWorkspace(type(Path())):
        role = "clerk"

    tab.render(ClerkWorkspace(path), Policy())


def test_a_clerk_can_only_add_a_note(held_run):
    db, run_id = held_run
    app = AppTest.from_function(_clerk_queue, args=(str(db),), default_timeout=60)
    app.run()
    assert not app.exception
    assert app.radio(key=f"action-{run_id}").options == ["Add note"]
    assert any("Only an Admin" in c.value for c in app.caption)
    app.text_area(key=f"reason-{run_id}").input("Called Northwind about the bank letter")
    submit(app, run_id)
    assert not app.exception
    assert len(queue.open_items(db)) == 1
    assert [r["action"] for r in store.resolutions(db, run_id)] == ["note"]


# ---------------- Send to vendor: the drafted email opened in the person's mail app ----------------
def send_links(app):
    return [b.url for b in app.link_button if b.label == "Send to vendor"]


@pytest.fixture
def emailed_review(tmp_path, monkeypatch):
    """Sample 04 (over-billed, REVIEW) as it arrives by email from the vendor's billing address."""
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    db = workspace.open_workspace(WS)
    file = "04_northwind_cars_over_billing.pdf"
    email = {"sender": "Northwind Billing <billing@northwind.example>", "subject": "Invoice",
             "received_at": "2026-12-11T17:05:00+00:00", "po_refs": []}
    r = run(pdf(file), file, db=db, today=TODAY, fields_override=golden(file), email=email)
    assert r["decision"] == "REVIEW"
    return db, r["run_id"]


def test_the_vendor_email_opens_in_the_mail_app_with_subject_and_message(po_review):
    app = open_app("none")
    [link] = send_links(app)
    # an invoice that didn't come by email has no address: the person types it in their mail app
    assert link.startswith("mailto:?subject=Which%20purchase%20order%20does%20TPC-2026-0001")
    assert "&body=Hello%20" in link


def test_an_emailed_invoice_fills_in_the_vendor_address(emailed_review):
    app = open_app("none")
    [link] = send_links(app)
    assert link.startswith("mailto:billing@northwind.example?subject=")


def test_an_ai_draft_has_its_own_send_button(po_review):
    _, run_id, _ = po_review
    app = open_app("fake")
    click(app, f"qdraft-{run_id}")
    links = send_links(app)
    assert len(links) == 2                                                    # the template's and the AI draft's
    assert any("subject=Which%20PO%20is%20TPC-2026-0001%20for%3F" in link for link in links)


def test_after_a_reject_the_email_to_send_has_a_send_button(po_review):
    _, run_id, _ = po_review
    app = open_app("none")
    app.radio(key=f"action-{run_id}").set_value("reject")
    app.text_area(key=f"reason-{run_id}").input("Vendor must confirm the PO")
    submit(app, run_id)
    [link] = send_links(app)                                                  # the item has left the queue
    assert "subject=Which%20purchase%20order%20does%20TPC-2026-0001" in link
