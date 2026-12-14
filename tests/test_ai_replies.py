"""AI replies that the schema allows but that are incomplete: a run must still reach a decision (SPEC 2: never
crash a run)."""
import copy

from engine.pipeline import run

from conftest import TODAY, golden, pdf


def ai_reads(fake_model, file, change):
    """The fake AI reads `file` as its golden fields, edited by `change`, and the pipeline runs on it."""
    fields = copy.deepcopy(golden(file))
    change(fields)
    fake_model["fields_by_file"] = {file: fields}
    return fields


def test_a_line_item_with_no_description_still_gets_a_decision(fresh_db, fake_model):
    file = "06_graphic_design_scanned_no_po.pdf"                        # no PO printed: the PO is inferred from the items
    ai_reads(fake_model, file, lambda f: f["line_items"][0].update(description=None))
    r = run(pdf(file), file, db=fresh_db, model_id="fake", today=TODAY)
    assert r["decision"] in {"APPROVE", "REVIEW"}


def test_a_tax_line_with_no_type_goes_to_a_person(fresh_db, fake_model):
    file = "01_litware_clean_po_match.pdf"
    ai_reads(fake_model, file, lambda f: f["tax_lines"][1].update(type=None))
    r = run(pdf(file), file, db=fresh_db, model_id="fake", today=TODAY)
    gst_type = next(c for c in r["checks"] if c["id"] == "gsttype")
    assert (gst_type["outcome"], gst_type["action"]) == ("fail", "REVIEW")
    assert "unlabelled" in gst_type["message"]
    assert r["decision"] == "REVIEW"


def test_an_unexpected_error_during_a_run_shows_a_plain_message(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from engine import workspace
    from ui.tabs import process

    from conftest import ROOT

    def broken_run(*args, **kwargs):
        raise TypeError("something the engine did not expect")

    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    monkeypatch.setattr(process, "run", broken_run)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    next(b for b in app.button if b.label == "Run process").click().run()
    assert not app.exception                                   # no traceback for the visitor
    assert any("Nothing was approved" in e.value for e in app.error)
