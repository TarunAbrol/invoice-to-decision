"""Accuracy: how each reader does on the 13 labelled samples, side by side.

Run an evaluation for one or more readers (the rules reader and any AI model with a key), then compare
decision accuracy on the familiar (core) and unfamiliar (unseen) samples, false approvals, field accuracy,
time and cost. Results are kept in data/shared.db, so the latest score of every reader is always shown.
"""
from __future__ import annotations

import csv
import io

import altair as alt
import pandas as pd
import streamlit as st

from engine import evaluate, shared
from engine.ai import catalogue

from ..components import card_title, empty_state, esc
from ..picker import NONE, option_label
from ..theme import DECISION_ORDER, DECISION_STYLE

GOOD, MISS, COSTLY = "#ecfdf3", "#fffaeb", "#fef3f2"   # right, wrong but safe, wrongly approved


def confusion(results: list[dict]) -> pd.DataFrame:
    """Expected decision (rows) against the reader's decision (columns)."""
    matrix = pd.DataFrame(0, index=DECISION_ORDER, columns=DECISION_ORDER)
    for r in results:
        matrix.loc[r["expected"], r["actual"]] += 1
    matrix.index.name, matrix.columns.name = "Expected", "Got"
    return matrix


def _shade(matrix: pd.DataFrame) -> pd.DataFrame:
    """Cell colours: the diagonal is right; a wrong APPROVE is the costly error; other misses go to a person."""
    def colour(expected: str, got: str) -> str:
        if not matrix.loc[expected, got]:
            return ""
        if expected == got:
            return f"background-color: {GOOD}"
        return f"background-color: {COSTLY if got == 'APPROVE' else MISS}"
    return pd.DataFrame([[colour(e, g) for g in matrix.columns] for e in matrix.index],
                        index=matrix.index, columns=matrix.columns)


def results_csv(evals: list[dict]) -> str:
    """Every reader's per-invoice results, one row per reader and invoice, with each field right or wrong."""
    columns = ["reader", "file", "set", "expected", "actual", "correct", "false_approval", "seconds",
               "fields_correct", *evaluate.FIELD_NAMES, "input_tokens", "output_tokens", "cost_usd", "notice"]
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns)
    writer.writeheader()
    for ev in evals:
        for r in ev["results"]:
            row = {k: r.get(k) for k in columns if k not in evaluate.FIELD_NAMES}
            writer.writerow({**row, **r["fields"], "reader": ev["label"]})
    return out.getvalue()


def _latest_per_reader(readers: list[str] | None) -> list[dict]:
    """The newest saved evaluation of each reader (rules reader first), optionally only some readers."""
    latest: dict[str, dict] = {}
    for run in shared.eval_runs(200):
        latest.setdefault(run["reader"], run)
    evals = [{"reader": key, "label": run["summary"].get("label", key), "summary": run["summary"],
              "results": run["results"], "started_at": run["started_at"]} for key, run in latest.items()]
    if readers:
        evals = [e for e in evals if e["reader"] in readers]
    return sorted(evals, key=lambda e: (e["reader"] != NONE, e["label"]))


def _run_card() -> None:
    with st.container(key="card-acc-run"):
        card_title("Run an evaluation")
        options = [NONE] + [m.id for m in catalogue.available_models()]
        selected = st.multiselect("Readers", options, default=[NONE], key="eval_readers", format_func=option_label)
        cached = st.checkbox("Use cached AI reads (free and instant)", value=True, key="eval_cached")
        helpers = st.checkbox("Also test the AI email drafts and PO suggestions", value=True, key="eval_assist")
        st.caption("Processes the 13 labelled samples in order on fresh demo data, with today set to the "
                   "scenario date, and scores every decision and 15 fields. Each AI reader makes up to 13 "
                   "calls unless its reads are cached, plus about 5 for the email and PO checks.")
        if not st.button("Run evaluation", type="primary", key="eval_run", disabled=not selected,
                         icon=":material/play_arrow:"):
            return
        bar = st.progress(0.0, text="Starting...")
        for i, reader in enumerate(selected):
            label = option_label(reader)

            def progress(n: int, count: int, file: str, i=i, label=label) -> None:
                bar.progress((i * count + n) / (len(selected) * count), text=f"{label}: {file} ({n + 1} of {count})")

            ev = evaluate.evaluate(None if reader == NONE else reader, allow_cache=cached, on_progress=progress,
                                   assist=helpers)
            if not ev.get("saved", True):
                st.warning(ev["not_saved"], icon=":material/warning:")
        bar.progress(1.0, text=f"Evaluated {len(selected)} reader{'s' if len(selected) > 1 else ''}.")
        st.session_state["eval_shown"] = selected


def _field_chart(results: list[dict]) -> alt.Chart:
    data = pd.DataFrame([{"field": name, "accuracy": sum(r["fields"][name] for r in results) / len(results)}
                         for name in evaluate.FIELD_NAMES])
    return (alt.Chart(data).mark_bar(cornerRadiusEnd=3, height=12, color="#2457d6")
            .encode(x=alt.X("accuracy:Q", title=None, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%")),
                    y=alt.Y("field:N", title=None, sort=evaluate.FIELD_NAMES, axis=alt.Axis(labelOverlap=False)),
                    tooltip=["field", alt.Tooltip("accuracy:Q", format=".0%")])
            .properties(height=24 * len(evaluate.FIELD_NAMES)))


def _detail(evals: list[dict]) -> None:
    with st.container(key="card-acc-detail"):
        card_title("One reader in detail")
        labels = {e["reader"]: e["label"] for e in evals}
        pick = st.selectbox("Reader", list(labels), format_func=labels.get, key="eval_detail")
        ev = next(e for e in evals if e["reader"] == pick)
        left, right = st.columns([0.48, 0.52], gap="medium")
        with left:
            st.markdown('<div class="itd-section">Decisions: expected (rows) against got (columns)</div>',
                        unsafe_allow_html=True)
            matrix = confusion(ev["results"])
            names = {d: d.title() for d in DECISION_ORDER}            # short labels keep all four columns visible
            shown = matrix.rename(index=names, columns=names)        # friendly labels, same cells
            colours = _shade(matrix).rename(index=names, columns=names)
            st.dataframe(shown.style.apply(lambda _: colours, axis=None), width="stretch")
            st.caption("Green: right. Amber: wrong but sent to a person. Red: approved when it should not "
                       "have been (a false approval).")
        with right:
            st.markdown('<div class="itd-section">Field accuracy</div>', unsafe_allow_html=True)
            st.altair_chart(_field_chart(ev["results"]), width="stretch")
        st.markdown('<div class="itd-section">Per invoice</div>', unsafe_allow_html=True)
        rows = [{"Invoice": r["file"], "Expected": DECISION_STYLE[r["expected"]]["label"],
                 "Got": DECISION_STYLE[r["actual"]]["label"], "Right": r["correct"],
                 "Fields": f"{r['fields_correct']}/{len(evaluate.FIELD_NAMES)}", "Seconds": r["seconds"],
                 **r["fields"]} for r in ev["results"]]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={"Seconds": st.column_config.NumberColumn(format="%.2f")})


def _history() -> None:
    runs = shared.eval_runs(50)
    with st.container(key="card-acc-history"):
        card_title("History")
        rows = [{"When": r["started_at"].replace("T", " "), "Reader": r["summary"].get("label", r["reader"]),
                 "Total": f"{r['summary']['correct_total']}/{r['summary']['n_total']}",
                 "False approvals": r["summary"]["false_approvals"],
                 "Field accuracy": f"{r['summary']['field_accuracy']:.0%}",
                 "Median s": round(r["summary"]["median_seconds"], 2),
                 "Cached reads": "yes" if r["summary"].get("cached_reads_allowed", True) else "no"} for r in runs]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def render() -> None:
    _run_card()
    evals = _latest_per_reader(st.session_state.get("eval_shown"))
    if not evals:
        with st.container(key="card-acc-empty"):
            empty_state("No evaluations yet. Pick the readers above and run one.")
        return
    with st.container(key="card-acc-results"):
        card_title("Results")
        st.markdown(f'<div class="itd-callout" style="border-color:#2457d6">{esc(evaluate.plain_english(evals))}'
                    f'</div>', unsafe_allow_html=True)
        st.dataframe(pd.DataFrame(evaluate.table_rows(evals)), hide_index=True, width="stretch")
        st.caption("Core: the 9 familiar samples (01-09). Unseen: 4 layouts and situations the rules were not "
                   "written for (10-13). A false approval is an invoice approved that should not have been, "
                   "the costly error; it should be 0. Email drafts: AI drafts for the invoices that need the "
                   "vendor that passed the fact check. PO suggestions: the right PO suggested where the rules "
                   "reader can't match one (sample 11).")
        st.download_button("Download results (CSV)", results_csv(evals), file_name="accuracy_results.csv",
                           mime="text/csv", icon=":material/download:")
    _detail(evals)
    _history()
