"""Dashboard: what the workspace has processed, the decisions, and each run's full audit trail."""
from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from engine import queue, store

from ..components import ai_read_panel, card_title, decision_card, empty_state, inr, stepper_html
from ..theme import DECISION_COLORS, DECISION_ORDER, DECISION_STYLE


def _decision_chart(done: pd.DataFrame) -> alt.Chart:
    counts = done["decision"].value_counts().reindex(DECISION_ORDER, fill_value=0).reset_index()
    counts.columns = ["decision", "invoices"]
    counts["label"] = counts["decision"].map(lambda d: DECISION_STYLE[d]["label"])
    return (alt.Chart(counts).mark_bar(cornerRadiusEnd=4, height=22)
            .encode(x=alt.X("invoices:Q", title=None, axis=alt.Axis(tickMinStep=1)),
                    y=alt.Y("label:N", title=None, sort=[DECISION_STYLE[d]["label"] for d in DECISION_ORDER]),
                    color=alt.Color("decision:N", scale=alt.Scale(domain=DECISION_ORDER, range=DECISION_COLORS),
                                    legend=None),
                    tooltip=["label", "invoices"])
            .properties(height=170))


def _runs_table(frame: pd.DataFrame) -> None:
    view = frame.assign(decision=frame["decision"].map(lambda d: DECISION_STYLE[d]["label"]))
    st.dataframe(view, hide_index=True, width="stretch", column_config={
        "id": st.column_config.NumberColumn("Run", format="#%d", width="small"),
        "started_at": st.column_config.DatetimeColumn("Processed", format="D MMM, HH:mm"),
        "file_name": "File", "decision": "Decision", "vendor": "Vendor", "invoice_number": "Invoice no.",
        "total": st.column_config.NumberColumn("Total (₹)", format="localized"),
        "po_number": "PO", "duration_ms": st.column_config.NumberColumn("Time (ms)", format="%d"),
        "headline": "Summary"})


def _resolutions(db: Path, run_id: int) -> None:
    """What people decided about this run in the work queue, oldest first."""
    rows = store.resolutions(db, run_id)
    if not rows:
        return
    st.markdown('<div class="itd-section">Work queue actions</div>', unsafe_allow_html=True)
    table = pd.DataFrame([{"When": r["created_at"].replace("T", " "), "Action": queue.ACTION_LABELS[r["action"]],
                           "Reason": r["reason"], "Amount (₹)": r["amount"]} for r in rows])
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "Amount (₹)": st.column_config.NumberColumn(format="localized")})


def render(db: Path) -> None:
    runs = pd.DataFrame(store.runs(db))
    done = runs[runs["decision"].notna()] if not runs.empty else runs
    if done.empty:
        with st.container(key="card-dash-empty"):
            empty_state("No runs yet. Process an invoice on the first tab and it will appear here.")
        return

    approved = done[done.decision == "APPROVE"]
    cols = st.columns(5)
    cols[0].metric("Invoices processed", len(done), border=True)
    cols[1].metric("Auto-approved", f"{len(approved) / len(done):.0%}", f"{len(approved)} invoices", border=True,
                   delta_color="off")
    waiting = done[done.queue_status == "open"]
    cols[2].metric("Open in work queue", len(waiting), border=True)
    cols[3].metric("Value approved", inr(approved.total.sum()), border=True)
    cols[4].metric("Avg processing time", f"{done.duration_ms.mean() / 1000:.1f} s", border=True)

    left, right = st.columns([0.62, 0.38], gap="medium")
    with left, st.container(key="card-dash-queue"):
        card_title("Waiting for a person")
        if waiting.empty:
            empty_state("Nothing waiting for a person.")
        else:
            _runs_table(waiting[["id", "decision", "vendor", "invoice_number", "total", "headline"]])
            st.caption("Resolve these on the Work queue tab.")
    with right, st.container(key="card-dash-chart"):
        card_title("Decisions")
        st.altair_chart(_decision_chart(done), width="stretch")

    with st.container(key="card-dash-runs"):
        card_title("All runs")
        _runs_table(done[["id", "started_at", "file_name", "decision", "vendor", "invoice_number", "total",
                          "po_number", "duration_ms"]])

    with st.container(key="card-dash-audit"):
        card_title("Audit trail")
        by_id = done.set_index("id")
        pick = st.selectbox("Open a run", done["id"].tolist(),
                            format_func=lambda i: f"#{i} · {by_id.loc[i, 'file_name']} · "
                                                  f"{DECISION_STYLE[by_id.loc[i, 'decision']]['label']}")
        run_row, stages = store.run_detail(db, int(pick))
        if run_row:
            result = json.loads(run_row["result_json"])
            decision_card(result)
            ai_read_panel(result)
            _resolutions(db, int(pick))
            st.markdown('<div class="itd-section">Stage timeline</div>', unsafe_allow_html=True)
            steps = []
            for s in stages:
                detail = json.loads(s["detail_json"])
                steps.append({"name": s["name"], "state": "done", "status": s["status"], "ms": s["duration_ms"],
                              "summary": s["summary"], "checks": detail.get("checks")})
            st.markdown(stepper_html(steps), unsafe_allow_html=True)
