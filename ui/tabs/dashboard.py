"""Dashboard: what the workspace has processed, the decisions, and each run's full audit trail."""
from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from engine import kpis, queue, store
from engine.ai.catalogue import format_usd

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


def _time_saved(hours: float) -> str:
    """Under an hour in minutes (6 min), otherwise in hours (1.5 h)."""
    return f"{hours * 60:.0f} min" if hours < 1 else f"{hours:.1f} h"


def _kpi_cards(k: dict, minutes_per_invoice: float) -> None:
    """Two rows of four: volume and time first, then rupee values and AI cost."""
    pct = "—" if k["auto_approved_pct"] is None else f"{k['auto_approved_pct']:.0%}"
    top = st.columns(4)
    top[0].metric("Invoices processed", k["processed"], border=True)
    top[1].metric("Auto-approved", pct, border=True,
                  help=f"{k['auto_approved']} of {k['processed']} invoices approved by the rules with no person "
                       f"involved.")
    top[2].metric("Open in work queue", k["open_in_queue"], border=True,
                  help="Held, review and reject decisions still waiting for a person.")
    top[3].metric("Hours saved", _time_saved(k["hours_saved"]), border=True,
                  help=f"Estimate: {k['auto_approved']} auto-approved invoices × {minutes_per_invoice:g} minutes a "
                       f"person would spend on each. The minutes are an assumption; change them in the sidebar.")
    bottom = st.columns(4)
    bottom[0].metric("Value approved", inr(k["approved_value"]), border=True,
                     help="Approved by the rules, plus what people approved in the work queue.")
    bottom[1].metric("Blocked by HOLD", inr(k["blocked_by_hold"]), border=True,
                     help="Invoices on hold for a fraud signal and not released.")
    bottom[2].metric("Duplicates prevented", inr(k["duplicates_prevented"]), border=True,
                     help="Invoices rejected because they were already in the AP ledger.")
    bottom[3].metric("AI spend", format_usd(k["ai_spend_usd"]), border=True,
                     help="What the AI reads in this workspace cost. Cached re-reads are free.")


def render(db: Path, minutes_per_invoice: float = kpis.MINUTES_PER_INVOICE) -> None:
    runs = pd.DataFrame(store.runs(db))
    done = runs[runs["decision"].notna()] if not runs.empty else runs
    if done.empty:
        with st.container(key="card-dash-empty"):
            empty_state("No runs yet. Process an invoice on the first tab and it will appear here.")
        return

    _kpi_cards(kpis.workspace_kpis(db, minutes_per_invoice), minutes_per_invoice)
    waiting = done[done.queue_status == "open"]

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
