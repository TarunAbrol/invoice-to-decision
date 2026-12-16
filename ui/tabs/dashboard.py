"""Dashboard: what the workspace has processed, the decisions, and each run's full audit trail."""
from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from engine import company_data, demo, kpis, queue, store
from engine.config import Policy
from engine.ai.catalogue import format_usd

from ..components import ai_read_panel, card_title, decision_card, empty_state, usd, stepper_html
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
        "total": st.column_config.NumberColumn("Total ($)", format="dollar"),
        "po_number": "PO", "duration_ms": st.column_config.NumberColumn("Time (ms)", format="%d"),
        "headline": "Summary", "actor_name": "By"})


def _resolutions(db: Path, run_id: int) -> None:
    """What people decided about this run in the work queue, oldest first."""
    rows = store.resolutions(db, run_id)
    if not rows:
        return
    st.markdown('<div class="itd-section">Work queue actions</div>', unsafe_allow_html=True)
    table = pd.DataFrame([{"When": r["created_at"].replace("T", " "), "By": r.get("actor_name") or "",
                           "Action": queue.ACTION_LABELS[r["action"]], "Reason": r["reason"], "Amount ($)": r["amount"]}
                          for r in rows])
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "Amount ($)": st.column_config.NumberColumn(format="dollar")})


def _time_saved(hours: float) -> str:
    """Under an hour in minutes (6 min), otherwise in hours (1.5 h)."""
    return f"{hours * 60:.0f} min" if hours < 1 else f"{hours:.1f} h"


def card_usd(amount) -> str:
    """A dollar value that fits a quarter-width card: $2.71M from a million up (the exact figure goes in the help)."""
    return f"${amount / 1_000_000:,.2f}M" if amount and abs(amount) >= 1_000_000 else usd(amount)


def _exact(amount) -> str:
    return f" Exact: {usd(amount)}." if amount and abs(amount) >= 1_000_000 else ""


def _kpi_cards(k: dict, minutes_per_invoice: float) -> None:
    """Two rows of four: volume and time first, then dollar values and AI cost."""
    pct = "—" if k["auto_approved_pct"] is None else f"{k['auto_approved_pct']:.0%}"
    top = st.columns(4)
    top[0].metric("Invoices processed", k["processed"], border=True)
    top[1].metric("Auto-approved", pct, border=True,
                  help=f"{k['auto_approved']} of {k['processed']} invoices approved by the rules without manual review.")
    top[2].metric("Open in work queue", k["open_in_queue"], border=True,
                  help="Invoices on hold, in review or rejected, awaiting action.")
    top[3].metric("Hours saved", _time_saved(k["hours_saved"]), border=True,
                  help=f"Estimate: {k['auto_approved']} auto-approved invoices × {minutes_per_invoice:g} minutes a "
                       f"person would spend on each. The minutes are an assumption; change them in the sidebar.")
    bottom = st.columns(4)
    bottom[0].metric("Value approved", card_usd(k["approved_value"]), border=True,
                     help="Approved by the rules, plus what people approved in the work queue." + _exact(k["approved_value"]))
    bottom[1].metric("Blocked by HOLD", card_usd(k["blocked_by_hold"]), border=True,
                     help="Invoices on hold for a fraud signal and not released." + _exact(k["blocked_by_hold"]))
    bottom[2].metric("Duplicates prevented", card_usd(k["duplicates_prevented"]), border=True,
                     help="Invoices rejected because they were already in the AP ledger."
                          + _exact(k["duplicates_prevented"]))
    bottom[3].metric("AI spend", format_usd(k["ai_spend_usd"]), border=True,
                     help="What the AI reads in this workspace cost. Cached re-reads are free.")


def _offer_samples(db: Path, policy: Policy | None) -> None:
    """On an empty dashboard of the demo company: process all the samples for real, so there is a history."""
    if company_data.company(db)["uses_own_data"]:
        return
    st.caption("Fill the dashboard in about two minutes: every sample invoice goes through the real process, read "
               "by the rules reader and OCR (no AI calls).")
    if st.button("Process all sample invoices", key="process_samples", type="primary",
                 icon=":material/playlist_play:"):
        bar = st.progress(0.0, text="Processing the samples...")
        demo.process_samples(db, policy, on_each=lambda i, n, r: bar.progress(
            i / n, text=f"{i} of {n}: {r['file_name']} → {r['decision']}"))
        st.rerun()


def render(db: Path, minutes_per_invoice: float = kpis.MINUTES_PER_INVOICE, policy: Policy | None = None) -> None:
    runs = pd.DataFrame(store.runs(db))
    done = runs[runs["decision"].notna()] if not runs.empty else runs
    if done.empty:
        with st.container(key="card-dash-empty"):
            empty_state("No invoices processed yet.")
            _offer_samples(db, policy)
        return

    _kpi_cards(kpis.workspace_kpis(db, minutes_per_invoice), minutes_per_invoice)
    waiting = done[done.queue_status == "open"]

    left, right = st.columns([0.62, 0.38], gap="medium")
    with left, st.container(key="card-dash-queue"):
        card_title("Awaiting review")
        if waiting.empty:
            empty_state("No invoices awaiting review.")
        else:
            _runs_table(waiting[["id", "decision", "vendor", "invoice_number", "total", "headline"]])
            st.caption("Resolve these on the Review page.")
    with right, st.container(key="card-dash-chart"):
        card_title("Decisions")
        st.altair_chart(_decision_chart(done), width="stretch")

    with st.container(key="card-dash-runs"):
        card_title("All runs")
        _runs_table(done[["id", "started_at", "actor_name", "file_name", "decision", "vendor", "invoice_number",
                          "total", "po_number", "duration_ms"]])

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
