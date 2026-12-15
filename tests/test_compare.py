"""Compare mode: the same invoice through several readers, each in its own throwaway workspace."""
import pytest

from engine import compare, workspace

from conftest import TODAY, fake_spec, pdf

INVOICE_01 = "01_litware_clean_po_match.pdf"


@pytest.fixture
def two_fakes(fake_model, monkeypatch):
    """Two catalogue models served by the fake reader (both return the golden fields)."""
    from engine.ai import catalogue

    specs = [fake_model["spec"], fake_spec(id="fake2", label="Second fake")]
    monkeypatch.setattr(catalogue, "load_catalogue", lambda path=None: specs)
    return fake_model


@pytest.fixture
def temp_paths(monkeypatch):
    """Records every temporary workspace compare mode opens."""
    paths, original = [], workspace.temp_workspace

    def recording():
        class Recorder:
            def __enter__(self):
                self.inner = original()
                path = self.inner.__enter__()
                paths.append(path)
                return path

            def __exit__(self, *exc):
                return self.inner.__exit__(*exc)
        return Recorder()

    monkeypatch.setattr(workspace, "temp_workspace", recording)
    return paths


def test_compare_runs_each_reader_in_its_own_temporary_workspace(two_fakes, temp_paths):
    columns = compare.compare_runs(pdf(INVOICE_01), INVOICE_01, ["fake", "fake2", None], today=TODAY)
    assert [c["model_id"] for c in columns] == ["fake", "fake2", None]
    assert [c["label"] for c in columns] == ["Fake reader", "Second fake", "Rules + OCR"]
    # Each column starts from fresh demo data, so the 2nd and 3rd runs are not duplicates of the 1st.
    assert [c["decision"] for c in columns] == ["APPROVE", "APPROVE", "APPROVE"]
    assert len(temp_paths) == 3 and len(set(temp_paths)) == 3
    assert not any(p.exists() for p in temp_paths)              # deleted afterwards


def test_compare_columns_carry_confidence_time_tokens_and_cost(two_fakes, temp_paths):
    ai, rules = compare.compare_runs(pdf(INVOICE_01), INVOICE_01, ["fake", None], today=TODAY)
    assert 0 < ai["confidence"] <= 1 and ai["seconds"] >= 0
    assert (ai["input_tokens"], ai["output_tokens"]) == (1500, 300)
    assert ai["cost_usd"] == pytest.approx(1500 * 0.10 / 1e6 + 300 * 0.50 / 1e6)
    assert ai["notice"] is None
    assert rules["input_tokens"] is None and rules["cost_usd"] is None
    assert rules["fields"]["invoice_number"] == ai["fields"]["invoice_number"]


def test_compare_uses_the_cache_unless_fresh(two_fakes, temp_paths):
    compare.compare_runs(pdf(INVOICE_01), INVOICE_01, ["fake", None], today=TODAY)
    again = compare.compare_runs(pdf(INVOICE_01), INVOICE_01, ["fake", None], today=TODAY)
    assert again[0]["cached"] is True
    fresh = compare.compare_runs(pdf(INVOICE_01), INVOICE_01, ["fake", None], today=TODAY, fresh=True)
    assert fresh[0]["cached"] is False


@pytest.mark.parametrize("ids", [["fake"], [None], ["a", "b", "c", "d"], ["a", "b", "c", "d", None]])
def test_compare_needs_two_readers_and_at_most_three_ai_models(ids):
    with pytest.raises(ValueError):
        compare.compare_runs(b"", "x.pdf", ids)


def column(**fields):
    base = {"vendor_tax_id": "94-3187265", "invoice_number": "INV-1", "invoice_date": "2026-12-04",
            "po_number": "PO-2026-0101", "subtotal": 1000.0, "tax_total": 150.0, "total": 1150.0,
            "bank_account": "40012345678", "routing_number": "121000358"}
    return {"fields": {**base, **fields}}


def row(rows, label):
    return next(r for r in rows if r["label"] == label)


def test_all_readers_agree():
    rows = compare.field_rows([column(), column(total=1150.04), column(invoice_number="inv 1")])
    assert compare.agreement_line(rows) == "All models agree"
    assert not any(any(r["differs"]) for r in rows)


def test_the_odd_one_out_is_highlighted_against_the_majority():
    rows = compare.field_rows([column(), column(), column(total=2500.0)])
    assert row(rows, "total")["differs"] == [False, False, True]
    assert row(rows, "total")["values"] == [1150.0, 1150.0, 2500.0]
    assert compare.agreement_line(rows) == "Models disagree on: total"


def test_two_readers_that_disagree_are_both_highlighted():
    rows = compare.field_rows([column(po_number=None, total=900.0), column()])
    assert row(rows, "PO")["differs"] == [True, True]
    assert compare.agreement_line(rows) == "Models disagree on: PO, total"


def test_compare_table_escapes_invoice_text_and_marks_differences():
    from ui.compare import fields_table_html

    columns = [{"label": "Model <A>", **column(invoice_number="<script>x</script>")},
               {"label": "Model B", **column(total=9999.0)}, {"label": "Model C", **column()}]
    rows = compare.field_rows(columns)
    html = fields_table_html(columns, rows)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "Model &lt;A&gt;" in html
    assert html.count('class="itd-cmp-diff"') == 2          # the odd invoice number and the odd total
    assert "$9,999" in html


def test_compare_mode_in_the_app_shows_one_column_per_reader(two_fakes, monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    from conftest import ROOT

    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
    app.run()
    app.toggle(key="compare_mode").set_value(True).run()
    app.multiselect(key="compare_readers").set_value(["fake", "fake2", "none"]).run()
    compare_button = next(b for b in app.button if b.label == "Compare readers")
    compare_button.click().run()
    assert not app.exception
    result = app.session_state["compare"]
    assert [c["label"] for c in result["columns"]] == ["Fake reader", "Second fake", "Rules + OCR"]
    page = " ".join(m.value for m in app.markdown)
    assert "All models agree" in page or "Models disagree on:" in page
    assert store_runs_untouched(app)


def store_runs_untouched(app) -> bool:
    """Comparing must not add runs to the visitor's own workspace."""
    from engine import store

    ws_id = app.session_state["workspace_id"]
    ws_id = ws_id[0] if isinstance(ws_id, list) else ws_id
    return store.runs(workspace.db_path(ws_id)) == []
