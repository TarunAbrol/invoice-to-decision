"""Process invoice: pick a sample, an email or uploaded PDFs, choose the AI reader, watch the 7 stages run live (one
invoice, or every new one in one click), and get the decision with its reasons, next action and vendor email. The
result shown is always the chosen invoice's own latest one."""
from __future__ import annotations

import hmac
import logging
from pathlib import Path

import streamlit as st

from engine import company_data, inbox, store
from engine.config import INVOICES, Policy
from engine.pipeline import STAGES
from engine.reader import file_sha256, ocr_available
from engine.settings import get_setting

from .. import batch
from .. import compare as compare_ui
from .. import email_source, picker
from ..assist_panel import ai_draft
from ..batch import Job
from ..components import (ai_read_panel, card_title, chip, decision_card, fields_view, first_page_image, pending_steps,
                          stepper_html, steps_from_result)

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


def _passcode_gate():
    """_passcode_ok, asked at most once a page: the chosen email and Run all new both need it."""
    answer = []

    def ok() -> bool:
        if not answer:
            answer.append(_passcode_ok())
        return answer[0]
    return ok


def _choose_uploads(db: Path) -> tuple[tuple[bytes | None, str | None, None], list[Job]]:
    """The uploaded PDF chosen to preview and run, and the uploaded files not processed yet (for Run all new)."""
    files = st.file_uploader("Invoice PDFs", type=["pdf"], accept_multiple_files=True, key="upload")
    st.caption("Files are read by the selected AI provider. Don't upload confidential documents.")
    if not files:
        return (None, None, None), []
    decisions = store.decisions_by_hash(db)
    hashes = [file_sha256(f.getvalue()) for f in files]
    index = 0
    if len(files) > 1:
        index = st.selectbox("Uploaded invoice", range(len(files)), key="upload_item", label_visibility="collapsed",
                             format_func=lambda i: f"{inbox.STATUS.get(decisions.get(hashes[i]), 'New')} · "
                                                   f"{files[i].name}")
    jobs, seen = [], set()
    for f, h in zip(files, hashes):
        if h not in decisions and h not in seen:
            seen.add(h)
            jobs.append(Job(f.name, None, f.getvalue))
    return (files[index].getvalue(), files[index].name, None), jobs


def _choose_invoice(db: Path, own_data: bool) -> tuple[tuple[bytes | None, str | None, dict | None], list[Job]]:
    """The PDF to process, its name and the email it came with (None for a sample or an upload), and the new
    invoices Run all new would process (received emails, or uploaded files, not processed yet)."""
    # with its own suppliers and POs an account sees no samples: they are billed to the demo company
    options = ["Email", "Upload a PDF"] if own_data else ["Sample invoice", "Email", "Upload a PDF"]
    source = st.segmented_control("Source", options, default=options[0], key="source",
                                  label_visibility="collapsed") or options[0]
    passcode_ok = _passcode_gate()
    if source == "Sample invoice":
        choice = st.selectbox("Sample", list(SAMPLES), key="sample",
                              format_func=lambda k: f"{k[:2]} · {SAMPLES[k]}")
        return ((Path(INVOICES) / choice).read_bytes(), choice, None), []
    if source == "Email":
        chosen = email_source.choose(db, passcode_ok)
        # emails anyone can send are uploads by another route: running them all needs the passcode too
        jobs = email_source.new_jobs(db)
        return chosen, jobs if jobs and passcode_ok() else []
    if not passcode_ok():
        return (None, None, None), []
    return _choose_uploads(db)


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
        card_title("Get started")
        st.info("Add your company details and import your suppliers and purchase orders to start processing "
                "invoices. To try the sample invoices, switch to the demo company.", icon=":material/settings:")
        st.page_link("ui/pages/settings.py", label="Go to Settings", icon=":material/arrow_forward:")


def _shown_result(db: Path, pdf_bytes: bytes | None) -> dict | None:
    """The chosen invoice's own latest result, or None when it hasn't been processed here: never another file's."""
    return store.latest_result(db, file_sha256(pdf_bytes)) if pdf_bytes else None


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
        card_title("Invoice", step=1)
        (pdf_bytes, name, email), jobs = _choose_invoice(db, company["uses_own_data"])
        if pdf_bytes:
            image = first_page_image(pdf_bytes)
            if image:
                st.image(image, caption=name, width="stretch")
            else:
                st.caption("Preview unavailable for this file.")
        comparing = st.session_state.get("compare_mode", False)
        go = st.button("Compare readers" if comparing else "Run process", type="primary", disabled=not pdf_bytes,
                       width="stretch", icon=":material/compare_arrows:" if comparing else ":material/play_arrow:")
        run_all = False
        if len(jobs) > 1 and not comparing:
            run_all = st.button(f"Run all new ({len(jobs)})", width="stretch", icon=":material/playlist_play:",
                                help="Run every invoice here that hasn't been processed yet, one after another.")

    with right:
        if comparing:
            if email:
                st.caption("Compare mode reads the PDF only: the email's PO is not used.")
            compare_ui.render(pdf_bytes, name, policy, go)
            return
        failed, ran = False, False
        with st.container(key="card-live"):
            card_title("Live run", step=2)
            progress, stepper = st.empty(), st.empty()
            shown = _shown_result(db, pdf_bytes)
            stepper.markdown(stepper_html(steps_from_result(shown) if shown else pending_steps(STAGES)),
                             unsafe_allow_html=True)
            if pace:
                st.caption(f"Slowed to {pace:.2f} s a stage so you can follow it; the time on each stage is real.")
            if go and pdf_bytes:
                st.session_state.pop("batch", None)
                ran = True
                result, problem = batch.run_one(db, pdf_bytes, name, policy, pace, stepper, email)
                st.session_state["last"] = result
                if problem:
                    failed = True
                    st.error(problem, icon=":material/error:")
            elif run_all:
                batch.run_all(db, jobs, policy, pace, stepper, progress)
                st.rerun()                   # so every email's status and the summary show the new decisions
        batch.summary_card()
        _result_cards(None if failed else _shown_result(db, pdf_bytes) if ran else shown, company["ap_email"])


def _result_cards(r: dict | None, ap_email: str) -> None:
    if not r:
        return
    with st.container(key="card-decision"):
        card_title("Decision", step=3)
        decision_card(r, ap_email)
        ai_draft(r, f"draft-{r['run_id']}", picker.selected_model_id(), ap_email)
    with st.container(key="card-details"):
        card_title("Reader")
        ai_read_panel(r)
        with st.expander("Extracted fields"):
            fields_view(r)
        with st.expander("Raw text the rules reader saw"):
            st.text(r["stages"][0]["detail"].get("text", "") or "(no text: scanned page without OCR)")
