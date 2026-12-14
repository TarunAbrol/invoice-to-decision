"""The Work queue tab, driven like a person would: pick an action, give a reason, submit."""
import pytest
from streamlit.testing.v1 import AppTest

from engine import queue, store, workspace
from engine.pipeline import run

from conftest import ROOT, TODAY, golden, pdf

WS = "queue001"


@pytest.fixture
def held_run(tmp_path, monkeypatch):
    """Sample 07 (changed bank account, HOLD) already processed in workspace WS."""
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    db = workspace.open_workspace(WS)
    file = "07_evergreen_bank_changed.pdf"
    r = run(pdf(file), file, db=db, today=TODAY, fields_override=golden(file))
    assert r["decision"] == "HOLD"
    return db, r["run_id"]


def open_app():
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.query_params["ws"] = WS
    app.run()
    return app


def submit(app, run_id):
    next(b for b in app.button if b.key == f"submit-{run_id}").click().run()


def test_queue_tab_shows_the_held_invoice_with_its_actions(held_run):
    _, run_id = held_run
    app = open_app()
    assert not app.exception
    assert [t.label for t in app.tabs][:2] == ["Process invoice", "Work queue"]   # fixed labels keep the open tab
    assert [m.value for m in app.metric][:3] == ["1", "0", "0"]                    # on hold, review, rejected
    assert app.radio(key=f"action-{run_id}").options == ["Keep on hold", "Release", "Reject as fraud"]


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
