"""Demo polish: the four headline edge cases, processing every sample in one click, honest stage times and
headlines that read right."""
import pytest
from streamlit.testing.v1 import AppTest

from engine import demo, workspace
from engine.pipeline import run
from ui.components import stepper_html
from ui.tabs import how, process

from conftest import ROOT, TODAY, golden, pdf

WS = "polish01"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    return workspace.open_workspace(WS)


def open_app(page):
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
    app.session_state["workspace_id"] = WS
    app.run()
    app.switch_page(f"ui/pages/{page}.py").run()
    return app


# ---------------- the four edge cases ----------------
def test_four_edge_cases_each_name_the_samples_that_show_them():
    assert len(how.EDGE_CASES) == 4
    shown = [s for case in how.EDGE_CASES for s in case["samples"]]
    assert set(shown) >= {"04_northwind_cars_over_billing.pdf", "05_litware_scanned_duplicate.pdf",
                          "06_graphic_design_scanned_no_po.pdf", "07_northwind_cars_bank_changed.pdf"}
    for case in how.EDGE_CASES:
        assert case["scenario"] and case["why"] and case["what"]


def test_the_sample_picker_marks_the_edge_cases():
    marked = sorted(f for f, label in process.SAMPLES.items() if label.startswith("Edge case:"))
    assert marked == ["04_northwind_cars_over_billing.pdf", "05_litware_scanned_duplicate.pdf",
                      "06_graphic_design_scanned_no_po.pdf", "07_northwind_cars_bank_changed.pdf"]


def test_how_it_works_opens_with_the_edge_cases(db):
    app = open_app("how")
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    for case in how.EDGE_CASES:
        assert case["title"] in text


# ---------------- process every sample in one click ----------------
def test_processing_all_samples_runs_each_once_in_order(db):
    seen = []
    results = demo.process_samples(db, today=TODAY, on_each=lambda i, n, r: seen.append((i, n, r["file_name"])))
    files = [r["file_name"] for r in results]
    assert files == sorted(files) and len(files) == len(process.SAMPLES)
    assert seen[0] == (1, len(files), files[0]) and seen[-1][0] == len(files)
    by_file = {r["file_name"]: r["decision"] for r in results}
    # text PDFs, so the result doesn't depend on OCR: one of each decision
    assert by_file["01_litware_clean_po_match.pdf"] == "APPROVE"
    assert by_file["04_northwind_cars_over_billing.pdf"] == "REVIEW"
    assert by_file["07_northwind_cars_bank_changed.pdf"] == "HOLD"
    assert by_file["08_fabrikam_tax_error.pdf"] == "REJECT"


def test_an_empty_dashboard_offers_to_process_the_samples(db, monkeypatch):
    def two_samples(db, policy=None, today=None, on_each=None):
        for file in ("01_litware_clean_po_match.pdf", "07_northwind_cars_bank_changed.pdf"):
            run(pdf(file), file, policy, db=db, today=TODAY, fields_override=golden(file))
    monkeypatch.setattr(demo, "process_samples", two_samples)
    app = open_app("insights")
    next(b for b in app.button if b.key == "process_samples").click().run()
    assert not app.exception
    assert "process_samples" not in {b.key for b in app.button}         # the dashboard is filled now
    assert app.metric[0].value == "2"


# ---------------- honest timings and clean headlines ----------------
def test_a_stage_under_a_millisecond_says_so_instead_of_zero():
    step = {"name": "Validate invoice", "state": "done", "status": "ok", "summary": "", "checks": []}
    assert "&lt;1 ms" in stepper_html([{**step, "ms": 0}])
    assert "1,234 ms" in stepper_html([{**step, "ms": 1234}])


def test_the_live_view_says_it_is_slowed_down_on_purpose(db):
    app = open_app("process")
    assert any("Slowed to" in c.value and "real" in c.value for c in app.caption)


def test_a_review_headline_doesnt_double_the_full_stop_after_inc(db):
    file = "02_fabrikam_multiline_services.pdf"
    r = run(pdf(file), file, db=db, today=TODAY, fields_override={**golden(file), "po_number": "PO-2026-2927"})
    assert r["decision"] == "REVIEW"
    assert "Fabrikam, Inc. Invoice cites" in r["headline"] and ".." not in r["headline"]


def test_a_million_or_more_fits_its_dashboard_card():
    # "$2,712,184.32" is cut off in a quarter-width card; the exact figure stays in the card's help
    from ui.tabs import dashboard
    assert dashboard.card_usd(2_712_184.32) == "$2.71M"
    assert dashboard.card_usd(842_467.46) == "$842,467.46"
