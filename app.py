"""Invoice to Decision: vendor invoice PDF in, reasoned accounts-payable decision out.

    streamlit run app.py

This file only lays out the page. The interface lives in ui/ (one module per tab) and the decision
engine in engine/.
"""
from __future__ import annotations

import streamlit as st

from engine import kpis, store
from engine.config import Policy
from engine.reader import ocr_available
from ui import assist_panel, auth, picker, state, theme
from ui.components import footer, header
from ui.tabs import accuracy, dashboard, how, master, process
from ui.tabs import queue as queue_tab

st.set_page_config(page_title="Invoice to Decision", page_icon=":material/receipt_long:", layout="wide")
theme.apply()
auth.prepare_database()
who = auth.gate()           # the sign-in page until someone signs in (none in local mode)
db = who.workspace          # this person's own runs, ledger and queue


def sidebar() -> tuple[Policy, float, float]:
    """Reader choice, policy thresholds and demo controls. Returns (policy, seconds per stage, minutes per
    invoice for the dashboard's hours-saved estimate)."""
    with st.sidebar:
        st.markdown("### Settings")
        picker.sidebar_picker()
        base = Policy()
        st.markdown("**Policy**")
        tolerance_pct = st.slider("PO over-billing tolerance (%)", 0.0, 5.0, base.tolerance_pct, 0.5)
        tolerance_abs = st.number_input("...capped at (₹)", 0, 50000, int(base.tolerance_abs), 500)
        max_age = st.number_input("Max invoice age (days)", 30, 365, base.max_invoice_age_days, 15)
        st.markdown("**Dashboard**")
        minutes = st.number_input("Minutes a person spends per invoice (assumption)", 1, 120,
                                  kpis.MINUTES_PER_INVOICE, 1, key="minutes_per_invoice",
                                  help="Used only for the dashboard's hours-saved estimate.")
        st.markdown("**Demo**")
        pace = st.slider("Pacing (seconds per stage)", 0.0, 1.5, 0.35, 0.05,
                         help="Slows the live view so viewers can follow each stage. "
                              "Processing itself takes well under a second without AI.")
        if st.button("Reset demo data", icon=":material/restart_alt:", width="stretch",
                     help="Restores vendors, POs and ledger, and clears the run history, in your workspace only."):
            store.reset(db)
            st.session_state.pop("last", None)
            assist_panel.forget_all()
            st.toast("Demo data reset for your workspace.", icon=":material/check_circle:")
        if who.kind == "local":
            st.caption(f"Workspace `{state.workspace_id()}`: your runs are private to this link. "
                       "Bookmark it to come back to them; unused workspaces are cleared after 7 days.")
        else:
            st.caption(f"Signed in as {who.name}")
            if st.button("Sign out", icon=":material/logout:", width="stretch"):
                auth.sign_out()
    policy = Policy(tolerance_pct=tolerance_pct, tolerance_abs=float(tolerance_abs), max_invoice_age_days=int(max_age))
    return policy, pace, float(minutes)


policy, pace, minutes_per_invoice = sidebar()
header(picker.reader_label(picker.selected_model_id()), ocr_ok=ocr_available())
# Tab labels stay fixed: Streamlit tracks the open tab by its label, so a changing count would jump the
# visitor back to the first tab after every action. The queue tab shows its own counts.
tab_process, tab_queue, tab_dashboard, tab_accuracy, tab_master, tab_how = st.tabs(
    ["Process invoice", "Work queue", "Dashboard", "Accuracy", "Master data", "How it works"])
with tab_process:
    process.render(db, policy, pace)
with tab_queue:
    queue_tab.render(db, policy)
with tab_dashboard:
    dashboard.render(db, minutes_per_invoice)
with tab_accuracy:
    accuracy.render()
with tab_master:
    master.render(db)
with tab_how:
    how.render()
footer()
