"""The Accuracy tab: comparison table, plain-English line, confusion matrix, field accuracy, CSV and history."""
import csv
import io

from streamlit.testing.v1 import AppTest

from engine import evaluate, shared, workspace
from ui.tabs import accuracy

from conftest import ROOT


def golden_eval(reader="none", label="Rules + OCR (no AI)"):
    """A real evaluation result (golden fields through the pipeline), relabelled as the given reader."""
    ev = evaluate.evaluate(None, inject_golden=True)
    ev["summary"]["label"] = label
    return {**ev, "reader": reader, "label": label}


def test_confusion_matrix_counts_expected_against_actual():
    results = [{"expected": "APPROVE", "actual": "APPROVE"}, {"expected": "APPROVE", "actual": "REVIEW"},
               {"expected": "HOLD", "actual": "HOLD"}]
    matrix = accuracy.confusion(results)
    assert list(matrix.index) == list(matrix.columns) == ["APPROVE", "REVIEW", "REJECT", "HOLD"]
    assert matrix.loc["APPROVE", "APPROVE"] == 1 and matrix.loc["APPROVE", "REVIEW"] == 1
    assert matrix.loc["HOLD", "HOLD"] == 1 and int(matrix.values.sum()) == 3


def test_csv_has_one_row_per_reader_and_invoice_with_every_field():
    ev = golden_eval()
    text = accuracy.results_csv([ev, golden_eval("fake", "Fake reader")])
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 28
    assert {"reader", "file", "expected", "actual", "correct", "false_approval", "seconds"} <= set(rows[0])
    assert set(evaluate.FIELD_NAMES) <= set(rows[0])
    assert rows[0]["reader"] == "Rules + OCR (no AI)" and rows[14]["reader"] == "Fake reader"


def test_accuracy_tab_shows_saved_results_and_runs_new_ones(tmp_path, monkeypatch):
    saved = golden_eval()
    shared.save_eval("none", saved["summary"], saved["results"])
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    calls = []

    def quick_evaluate(reader_id, allow_cache=True, on_progress=None, **kw):
        calls.append((reader_id, allow_cache, kw.get("assist")))
        for n in range(14):
            on_progress(n, 14, f"{n + 1:02d}.pdf")
        shared.save_eval("none", saved["summary"], saved["results"])
        return {**saved, "reader": "none"}

    monkeypatch.setattr(evaluate, "evaluate", quick_evaluate)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    app.switch_page("ui/pages/settings.py").run()                   # Model accuracy lives under Settings
    assert not app.exception
    page = " ".join(m.value for m in app.markdown)
    assert "decide all 14 correctly" in page                       # sentence built from the saved numbers
    app.multiselect(key="eval_readers").set_value(["none"]).run()
    next(b for b in app.button if b.key == "eval_run").click().run()
    assert not app.exception
    assert calls == [(None, True, True)]                             # cached reads, helper checks on
    assert len(shared.eval_runs()) == 2
    tables = [d.value for d in app.dataframe if "False approvals" in d.value.columns and "Core" in d.value.columns]
    assert {"Email drafts", "PO suggestions"} <= set(tables[0].columns)
