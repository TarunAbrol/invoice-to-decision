"""Invoice-to-Decision: the demo app.

    streamlit run app.py

Tabs:
  Process invoice  - pick or upload a PDF, watch each stage run live, get a reasoned decision
  Dashboard        - every run: decisions, timings, work queue, full audit trail per run
  Master data      - vendors, purchase orders (with billed/remaining), AP ledger
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd
import streamlit as st

from engine import store
from engine.ai import catalogue
from engine.config import INVOICES, Policy
from engine.pipeline import STAGES, run
from engine.reader import _render_pages
from engine.rules import rs

st.set_page_config(page_title="Invoice to Decision", layout="wide")
store.ensure()

ICON = {"pending": "○", "running": "◐", "ok": "✓", "warn": "!", "REVIEW": "?", "HOLD": "⛔", "REJECT": "✗", "APPROVE": "✓"}
COLOR = {"ok": "#1e7b34", "warn": "#b26a00", "REVIEW": "#b26a00", "HOLD": "#b00020", "REJECT": "#b00020",
         "running": "#2b5fd9", "pending": "#8a8f98", "APPROVE": "#1e7b34"}
DECISION_TEXT = {"APPROVE": "Approved", "REVIEW": "Needs review", "HOLD": "On hold (fraud check)", "REJECT": "Rejected"}

SAMPLES = {
    "01_apex_clean_po_match.pdf": "Happy path: clean PDF, PO matches",
    "02_cobalt_services_multiline.pdf": "Happy path: services, PO written as PO/2026/0155",
    "03_brightline_partial_bill.pdf": "Partial bill on a PO already 60% billed",
    "04_brightline_over_billing.pdf": "Edge: second part-bill overshoots the PO",
    "05_apex_scanned_duplicate.pdf": "Edge: scanned re-send of a paid invoice",
    "06_delta_scanned_no_po.pdf": "Edge: scanned, no PO number, two open POs",
    "07_evergreen_bank_changed.pdf": "Edge: bank account differs from master",
    "08_cobalt_tax_error.pdf": "Edge: GST amount is wrong",
    "09_granite_tax_inclusive.pdf": "Messy: GST hidden inside the total",
}

# ---------------- sidebar ----------------
with st.sidebar:
    st.header("Invoice to Decision")
    st.caption("Vendor invoice PDF in, reasoned AP decision out.")
    base = Policy()
    listed = catalogue.listed_models()
    options = [None] + [m.id for m in listed]
    labels = {None: "None (rules + OCR, no AI)", **{m.id: m.label for m in listed}}
    default = catalogue.default_model_id()
    model_id = st.selectbox("AI reader", options, index=options.index(default) if default in options else 0,
                            format_func=lambda k: labels[k],
                            help="The AI only reads the invoice; the rules decide. The rules reader always runs as a cross-check.")
    st.subheader("Policy")
    tol_pct = st.slider("PO over-billing tolerance (%)", 0.0, 5.0, base.tolerance_pct, 0.5)
    tol_abs = st.number_input("...capped at (Rs)", 0, 50000, int(base.tolerance_abs), 500)
    max_age = st.number_input("Max invoice age (days)", 30, 365, base.max_invoice_age_days, 15)
    pace = st.slider("Demo pacing (seconds per stage)", 0.0, 1.5, 0.5, 0.1,
                     help="Slows the live view so viewers can follow each stage. Processing itself takes well under a second.")
    st.divider()
    if st.button("Reset demo data", help="Restores vendors, POs and ledger; clears run history."):
        store.reset()
        st.session_state.pop("last", None)
        st.success("Demo data reset.")

policy = Policy(tolerance_pct=tol_pct, tolerance_abs=float(tol_abs), max_invoice_age_days=int(max_age))

tab_run, tab_dash, tab_data = st.tabs(["Process invoice", "Dashboard", "Master data"])


def stage_row(slot, idx, name, state, status=None, ms=None, summary="", checks=None):
    key = state if state != "done" else (status or "ok")
    with slot.container():
        c1, c2 = st.columns([0.06, 0.94])
        c1.markdown(f"<div style='font-size:22px;color:{COLOR[key]};text-align:center'>{ICON[key]}</div>",
                    unsafe_allow_html=True)
        t = f" · {ms} ms" if ms is not None else ""
        c2.markdown(f"**{idx + 1}. {name}**<span style='color:#8a8f98'>{t}</span><br>"
                    f"<span style='color:#444'>{summary}</span>", unsafe_allow_html=True)
        if checks:
            with c2.expander(f"{len(checks)} check(s)", expanded=any(c['action'] for c in checks)):
                for ck in checks:
                    k = ck["action"] or {"pass": "ok", "info": "ok", "warn": "warn", "fail": "REVIEW"}[ck["outcome"]]
                    st.markdown(f"<span style='color:{COLOR[k]}'>{ICON[k]}</span> **{ck['label']}**: {ck['message']}",
                                unsafe_allow_html=True)


def decision_card(r):
    d = r["decision"]
    st.markdown(
        f"<div style='border-left:6px solid {COLOR[d]};padding:12px 16px;background:#f7f8fa;border-radius:6px'>"
        f"<div style='font-size:13px;color:#555'>DECISION · confidence {r['confidence_level']} ({r['confidence']:.0%}) · "
        f"{r['duration_ms']} ms · run #{r['run_id']}</div>"
        f"<div style='font-size:24px;font-weight:700;color:{COLOR[d]}'>{DECISION_TEXT[d]}</div>"
        f"<div style='font-size:15px;margin-top:4px'>{r['headline']}</div></div>", unsafe_allow_html=True)
    st.markdown("**Why**")
    for m in r["reasons"]:
        st.markdown(f"- {m}")
    if r.get("other_flags"):
        st.markdown("**Also flagged**")
        for m in r["other_flags"]:
            st.markdown(f"- {m}")
    st.markdown("**Next action**")
    st.info(r["next_action"])
    if r.get("message"):
        st.markdown("**Draft message to vendor**")
        st.code(r["message"], language=None)


def fields_view(r):
    f = r["fields"]
    keys = [("Vendor (as printed)", f.get("vendor_name")), ("Vendor GSTIN", f.get("vendor_gstin")),
            ("Billed-to GSTIN", f.get("buyer_gstin")), ("Invoice number", f.get("invoice_number")),
            ("Invoice date", f.get("invoice_date")), ("Due date", f.get("due_date")),
            ("PO (as printed)", f.get("po_number") or "none printed"), ("PO matched", r.get("po_matched")),
            ("Taxable value", rs(f.get("subtotal"))), ("GST", rs(f.get("tax_total"))), ("Total", rs(f.get("total"))),
            ("Bank account", f.get("bank_account")), ("IFSC", f.get("ifsc"))]
    st.dataframe(pd.DataFrame(keys, columns=["Field", "Value"]).astype(str), hide_index=True, use_container_width=True)
    if f.get("line_items"):
        st.markdown("**Line items**")
        st.dataframe(pd.DataFrame(f["line_items"]), hide_index=True, use_container_width=True)
    info = r.get("po_info") or {}
    if info.get("candidates"):
        st.markdown("**PO candidates considered**")
        st.dataframe(pd.DataFrame(info["candidates"]), hide_index=True, use_container_width=True)


# ---------------- tab: process ----------------
with tab_run:
    left, right = st.columns([0.36, 0.64])
    with left:
        src = st.radio("Input", ["Sample invoice", "Upload a PDF"], horizontal=True)
        pdf_bytes, name = None, None
        if src == "Sample invoice":
            choice = st.selectbox("Sample", list(SAMPLES), format_func=lambda k: f"{k[:2]} · {SAMPLES[k]}")
            pdf_bytes, name = (Path(INVOICES) / choice).read_bytes(), choice
        else:
            up = st.file_uploader("Invoice PDF", type=["pdf"])
            if up:
                pdf_bytes, name = up.getvalue(), up.name
        if pdf_bytes:
            try:
                st.image(_render_pages(pdf_bytes, dpi=70)[0], caption=name, use_container_width=True)
            except Exception as e:
                st.caption(f"Preview unavailable: {e}")
        go = st.button("Run process", type="primary", disabled=not pdf_bytes, use_container_width=True)

    with right:
        st.subheader("Live run")
        slots = [st.empty() for _ in STAGES]
        for i, n in enumerate(STAGES):
            stage_row(slots[i], i, n, "pending", summary="Waiting")
        out = st.container()

        if go and pdf_bytes:
            def on_stage(ev):
                if ev["state"] == "running":
                    stage_row(slots[ev["idx"]], ev["idx"], ev["name"], "running", summary="Running...")
                else:
                    stage_row(slots[ev["idx"]], ev["idx"], ev["name"], "done", ev["status"], ev["ms"], ev["summary"],
                              ev["checks"])
                    if pace:
                        time.sleep(pace)
            result = run(pdf_bytes, name, policy, model_id=model_id, on_stage=on_stage)
            st.session_state["last"] = result
        elif st.session_state.get("last"):
            r = st.session_state["last"]
            for ev in r["stages"]:
                stage_row(slots[ev["idx"]], ev["idx"], ev["name"], "done", ev["status"], ev["ms"], ev["summary"], ev["checks"])

        if st.session_state.get("last"):
            r = st.session_state["last"]
            with out:
                st.divider()
                decision_card(r)
                with st.expander("Extracted fields", expanded=False):
                    fields_view(r)
                with st.expander("Raw text the reader saw"):
                    st.text(r["stages"][0]["detail"].get("text", ""))

# ---------------- tab: dashboard ----------------
with tab_dash:
    runs = pd.DataFrame(store.runs())
    if runs.empty:
        st.info("No runs yet. Process an invoice first.")
    else:
        done = runs[runs["decision"].notna()]
        c = st.columns(6)
        c[0].metric("Invoices processed", len(done))
        c[1].metric("Auto-approved", int((done.decision == "APPROVE").sum()),
                    f"{(done.decision == 'APPROVE').mean():.0%} straight-through")
        c[2].metric("Needs review", int((done.decision == "REVIEW").sum()))
        c[3].metric("On hold (fraud)", int((done.decision == "HOLD").sum()))
        c[4].metric("Rejected", int((done.decision == "REJECT").sum()))
        c[5].metric("Avg processing time", f"{done.duration_ms.mean():.0f} ms")
        a, b = st.columns([0.55, 0.45])
        with a:
            st.markdown("**Work queue (needs a person)**")
            queue = done[done.decision.isin(["REVIEW", "HOLD"])][["id", "decision", "vendor", "invoice_number", "total", "headline"]]
            st.dataframe(queue, hide_index=True, use_container_width=True)
        with b:
            st.markdown("**Decisions**")
            st.bar_chart(done.decision.value_counts())
            st.metric("Value approved", rs(done[done.decision == "APPROVE"].total.sum()))
        st.markdown("**All runs**")
        view = done[["id", "started_at", "file_name", "decision", "vendor", "invoice_number", "total", "po_number", "duration_ms"]]
        st.dataframe(view, hide_index=True, use_container_width=True)
        pick = st.selectbox("Open a run's audit trail", done["id"].tolist(),
                            format_func=lambda i: f"#{i} · {done.set_index('id').loc[i, 'file_name']} · "
                                                  f"{done.set_index('id').loc[i, 'decision']}")
        run_row, stages = store.run_detail(int(pick))
        if run_row:
            res = json.loads(run_row["result_json"])
            decision_card(res)
            st.markdown("**Stage timeline**")
            for s in stages:
                det = json.loads(s["detail_json"])
                stage_row(st.empty(), s["idx"], s["name"], "done", s["status"], s["duration_ms"], s["summary"],
                          det.get("checks"))

# ---------------- tab: master data ----------------
with tab_data:
    st.markdown("**Vendor master**")
    st.dataframe(pd.DataFrame(store.vendors()), hide_index=True, use_container_width=True)
    st.markdown("**Purchase orders**")
    po = pd.DataFrame(store.purchase_orders())
    po["remaining"] = po["amount_ex_tax"] - po["invoiced_to_date"]
    st.dataframe(po, hide_index=True, use_container_width=True)
    st.markdown("**AP ledger (approved and paid)**")
    st.dataframe(pd.DataFrame(store.ledger()), hide_index=True, use_container_width=True)
