"""The Dashboard KPIs and the How it works tab, as a visitor sees them."""
import pytest
from streamlit.testing.v1 import AppTest

from engine import workspace
from engine.pipeline import run
from ui.tabs import how

from conftest import ROOT, TODAY, golden, pdf

WS = "dash0001"


@pytest.fixture
def three_runs(tmp_path, monkeypatch):
    """Workspace WS with sample 01 approved, 05 rejected as its duplicate and 07 held for a changed bank."""
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    db = workspace.open_workspace(WS)
    for file in ("01_litware_clean_po_match.pdf", "05_litware_scanned_duplicate.pdf", "07_northwind_cars_bank_changed.pdf"):
        run(pdf(file), file, db=db, today=TODAY, fields_override=golden(file))
    return db


def open_app(page="insights"):
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.session_state["workspace_id"] = WS
    app.run()
    app.switch_page(f"ui/pages/{page}.py").run()
    return app


def metrics(app) -> dict:
    return {m.label: m.value for m in app.metric}


def test_dashboard_shows_every_kpi_for_the_workspace(three_runs):
    app = open_app()
    assert not app.exception
    shown = metrics(app)
    assert shown["Invoices processed"] == "3"
    assert shown["Auto-approved"] == "33%"
    assert shown["Open in work queue"] == "2"
    assert shown["Value approved"] == "₹7,34,77,814"
    assert shown["Blocked by HOLD"] == "₹7,27,175"
    assert shown["Duplicates prevented"] == "₹69,839"
    assert shown["AI spend"] == "$0"                        # the rules reader costs nothing
    assert shown["Hours saved"] == "6 min"                  # one auto-approval at 6 minutes each


def test_minutes_per_invoice_is_an_editable_assumption(three_runs):
    app = open_app("settings")                                              # the assumption is set in Settings
    minutes = app.number_input(key="w_minutes")
    assert minutes.value == 6 and "estimate" in minutes.help.lower()
    minutes.set_value(90).run()
    app.switch_page("ui/pages/insights.py").run()
    assert metrics(app)["Hours saved"] == "1.5 h"


def test_how_it_works_tab_explains_stages_rules_and_confidence(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    app = open_app("how")
    assert not app.exception
    page = " ".join(m.value for m in app.markdown)
    assert how.AI_LINE in page
    assert "×0.6" in page and "×0.9" in page                                 # factors from the engine
    for checks in how.RULES.values():
        assert all(name in page for name, _, _ in checks)


def test_how_it_works_explains_email_intake_mixed_pdfs_and_the_po_from_email(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    app = open_app("how")
    page = " ".join(m.value for m in app.markdown)
    assert "Forward" in page and "Check mail" in page                        # email intake
    assert "scanned page" in page and "cover letter" in page                 # mixed PDFs
    assert "the email names" in page                                         # the PO taken from the email
    assert "taken from the email" in page                                    # the new confidence factor label
