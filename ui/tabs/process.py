"""Process invoice: pick a sample, an email or an uploaded PDF, choose the AI reader, watch the 7 stages run
live, and get the decision with its reasons, next action and vendor email."""
from __future__ import annotations

import hmac
import logging
import time
from pathlib import Path

import streamlit as st

from engine import company_data, store
from engine.config import INVOICES, Policy
from engine.pipeline import STAGES, run
from engine.reader import UnreadableDocument, ocr_available
from engine.settings import get_setting

from .. import compare as compare_ui
from .. import email_source, picker
from ..assist_panel import ai_draft
from ..components import (ai_read_panel, card_title, chip, decision_card, fields_view, first_page_image, pending_steps,
                          stepper_html, steps_from_result)

RUN_FAILED = "Processing failed. Nothing was approved or added to the ledger. Try again or choose another reader."
log = logging.getLogger(__name__)

SAMPLES = {
    "01_litware_clean_po_match.pdf": "Clean PDF, PO matches",
    "02_fabrikam_multiline_services.pdf": "Multi-line, PO written as PO/2026/2060",
    "03_northwind_cars_partial_bill.pdf": "Part-bill on a PO already 65% billed",
    "04_northwind_cars_over_billing.pdf": "Edge case: next part-bill overshoots the PO (run 03 first)",
    "05_litware_scanned_duplicate.pdf": "Edge case: scanned re-send of an invoice already paid",
    "06_graphic_design_scanned_no_po.pdf": "Edge case: scan with no PO number; two open POs",
    "07_northwind_cars_bank_changed.pdf": "Edge case: bank account differs from the vendor master",
    "08_fabrikam_tax_error.pdf": "Sales tax amount is wrong",
    "09_adatum_tax_inclusive.pdf": "Sales tax hidden inside one total",
    "10_contoso_new_layout.pdf": "Unseen layout: Document No., Levy, Net Payable",
    "11_phone_company_bundled_implied_po.pdf": "One lump-sum line; PO only implied",
    "12_graphic_design_phone_photo.pdf": "Phone photo of a printed invoice",
    "13_adatum_missing_number.pdf": "Invoice number missing",
    "14_adatum_cover_letter_and_scan.pdf": "Typed cover letter, then the invoice as a scan",
}


def _passcode_ok() -> bool:
    """Uploads can be protected with UPLOAD_PASSCODE (samples never need it)."""
    expected = get_setting("UPLOAD_PASSCODE")
    if not expected:
        return True
    typed = st.text_input("Upload passcode", type="password", help="Ask the owner of this demo for the passcode.")
    if typed and not hmac.compare_digest(typed, expected):
        st.error("That passcode isn't right.")
    return bool(typed) and hmac.compare_digest(typed, expected)


def _choose_invoice(db: Path, own_data: bool) -> tuple[bytes | None, str | None, dict | None]:
    """The PDF to process, its name, and the email it came with (None for a sample or an upload)."""
    # with its own suppliers and POs an account sees no samples: they are billed to the demo company
    options = ["Email", "Upload a PDF"] if own_data else ["Sample invoice", "Email", "Upload a PDF"]
    source = st.segmented_control("Source", options, default=options[0], key="source",
                                  label_visibility="collapsed") or options[0]
    if source == "Sample invoice":
        choice = st.selectbox("Sample", list(SAMPLES), key="sample",
                              format_func=lambda k: f"{k[:2]} · {SAMPLES[k]}")
        return (Path(INVOICES) / choice).read_bytes(), choice, None
    if source == "Email":
        return email_source.choose(db, _passcode_ok)
    if not _passcode_ok():
        return None, None, None
    upload = st.file_uploader("Invoice PDF", type=["pdf"], key="upload")
    st.caption("Files are read by the selected AI provider. Don't upload confidential documents.")
    return (upload.getvalue(), upload.name, None) if upload else (None, None, None)


def _reader_bar() -> None:
    with st.container(key="card-reader"):
        left, middle, toggle, right = st.columns([0.32, 0.26, 0.19, 0.23], vertical_alignment="center")
        with left:
            picker.reader_picker()
        with middle:
            st.markdown(" ".join(chip(b, muted=True) for b in picker.selected_badges()), unsafe_allow_html=True)
        with toggle:
            st.toggle("Compare models", key="compare_mode",
                      help="Run the same invoice through several readers side by side. Your workspace is unchanged.")
        with right:
            st.checkbox("Fresh read (skip cache)", key="fresh_read",
                        help="Re-read with the AI even if this file was read before. Costs a fresh AI call.")


def _setup_card() -> None:
    """A new account has no company or suppliers yet, so there is nothing to check an invoice against."""
    with st.container(key="card-setup"):
        card_title("Set up your workspace")
        st.info("Add your company details and import your suppliers and purchase orders to start processing "
                "invoices. To try the sample invoices, switch to the demo company.", icon=":material/settings:")
        st.page_link("ui/pages/settings.py", label="Go to Settings", icon=":material/arrow_forward:")


def render(db: Path, policy: Policy, pace: float) -> None:
    company = company_data.company(db)
    if not company["name"] or not store.vendors(db):
        _setup_card()
        return
    _reader_bar()
    if not ocr_available():
        st.info("OCR not available on this server: scanned invoices are read by the AI reader, "
                "or sent for review when no AI reader is selected.", icon=":material/info:")

    left, right = st.columns([0.4, 0.6], gap="medium")
    with left, st.container(key="card-input"):
        card_title("Choose an invoice", step=1)
        pdf_bytes, name, email = _choose_invoice(db, company["uses_own_data"])
        if pdf_bytes:
            image = first_page_image(pdf_bytes)
            if image:
                st.image(image, caption=name, width="stretch")
            else:
                st.caption("Preview unavailable for this file.")
        comparing = st.session_state.get("compare_mode", False)
        go = st.button("Compare readers" if comparing else "Run process", type="primary", disabled=not pdf_bytes,
                       width="stretch", icon=":material/compare_arrows:" if comparing else ":material/play_arrow:")

    with right:
        if comparing:
            if email:
                st.caption("Compare mode reads the PDF only: the email's PO is not used.")
            compare_ui.render(pdf_bytes, name, policy, go)
            return
        with st.container(key="card-live"):
            card_title("Live run", step=2)
            stepper = st.empty()
            last = st.session_state.get("last")
            stepper.markdown(stepper_html(steps_from_result(last) if last else pending_steps(STAGES)),
                             unsafe_allow_html=True)
            if pace:
                st.caption(f"Slowed to {pace:.2f} s a stage so you can follow it; the time on each stage is real.")
            if go and pdf_bytes:
                _run_live(db, pdf_bytes, name, policy, pace, stepper, email)
        _result_cards(company["ap_email"])


def _run_live(db: Path, pdf_bytes: bytes, name: str, policy: Policy, pace: float, stepper,
              email: dict | None = None) -> None:
    steps = pending_steps(STAGES)

    def on_stage(event):
        step = steps[event["idx"]]
        if event["state"] == "running":
            step.update(state="running", summary="Running...")
        else:
            step.update(state="done", status=event["status"], ms=event["ms"], summary=event["summary"],
                        checks=event["checks"])
        stepper.markdown(stepper_html(steps), unsafe_allow_html=True)
        if event["state"] == "done" and pace:
            time.sleep(pace)

    try:
        st.session_state["last"] = run(pdf_bytes, name, policy, db=db, model_id=picker.selected_model_id(),
                                       fresh=st.session_state.get("fresh_read", False), on_stage=on_stage,
                                       email=email)
    except UnreadableDocument as e:
        st.session_state.pop("last", None)
        st.error(str(e), icon=":material/error:")
    except Exception:                        # a bug must never show a visitor a traceback, or look like a decision
        log.exception("Run failed for %s", name)
        st.session_state.pop("last", None)
        st.error(RUN_FAILED, icon=":material/error:")


def _result_cards(ap_email: str) -> None:
    r = st.session_state.get("last")
    if not r:
        return
    with st.container(key="card-decision"):
        card_title("Decision", step=3)
        decision_card(r, ap_email)
        ai_draft(r, f"draft-{r['run_id']}", picker.selected_model_id(), ap_email)
    with st.container(key="card-details"):
        card_title("How it was read")
        ai_read_panel(r)
        with st.expander("Extracted fields"):
            fields_view(r)
        with st.expander("Raw text the rules reader saw"):
            st.text(r["stages"][0]["detail"].get("text", "") or "(no text: scanned page without OCR)")
