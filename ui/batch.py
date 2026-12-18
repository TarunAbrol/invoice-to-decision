"""Running invoices in the live view: one at a time, or many in one click (every new email, or several uploaded
PDFs) one after another, followed by a short summary of what each one got."""
from __future__ import annotations

import html
import logging
import time
from collections import Counter
from dataclasses import dataclass
from typing import Callable

import streamlit as st

from engine.config import Policy
from engine.pipeline import STAGES, run
from engine.reader import UnreadableDocument

from . import picker
from .components import card_title, chip, decision_chip, pending_steps, stepper_html, usd
from .theme import DECISION_ORDER

RUN_FAILED = "Processing failed. Nothing was approved or added to the ledger. Try again or choose another reader."
NOT_PROCESSED = "not processed"
COUNT_WORDS = {"APPROVE": "approved", "REVIEW": "for review", "REJECT": "rejected", "HOLD": "on hold"}
log = logging.getLogger(__name__)


@dataclass
class Job:
    """One invoice to run: its file name, the email it came with (None for an upload) and how to get its PDF."""
    name: str
    email: dict | None
    load: Callable[[], bytes | None]


def run_one(db, pdf_bytes: bytes, name: str, policy: Policy, pace: float, stepper,
            email: dict | None = None) -> tuple[dict | None, str | None]:
    """Run one invoice, drawing its seven stages live in stepper. Returns (result, None), or (None, a message for
    the person) when it couldn't be processed: nothing is approved or added to the ledger then."""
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
        return run(pdf_bytes, name, policy, db=db, model_id=picker.selected_model_id(),
                   fresh=st.session_state.get("fresh_read", False), on_stage=on_stage, email=email), None
    except UnreadableDocument as e:
        return None, str(e)
    except Exception:                        # a bug must never show a visitor a traceback, or look like a decision
        log.exception("Run failed for %s", name)
        return None, RUN_FAILED


def run_all(db, jobs: list[Job], policy: Policy, pace: float, stepper, progress) -> None:
    """Run every job in turn in the live view and keep a one-line summary of each for the Batch results card.
    One that can't be processed doesn't stop the others."""
    rows = []
    for n, job in enumerate(jobs, start=1):
        progress.caption(f"Invoice {n} of {len(jobs)}: {job.name}")
        pdf_bytes = job.load()
        result, problem = (run_one(db, pdf_bytes, job.name, policy, pace, stepper, job.email) if pdf_bytes
                           else (None, "The PDF is no longer available."))
        if result:
            st.session_state["last"] = result
            fields = result.get("fields") or {}
            rows.append({"name": job.name, "decision": result["decision"], "vendor": result.get("vendor_name"),
                         "invoice_number": fields.get("invoice_number"), "total": fields.get("total")})
        else:
            rows.append({"name": job.name, "decision": None, "problem": problem})
    progress.empty()
    st.session_state["batch"] = rows


def counts(rows: list[dict]) -> str:
    """'3 run: 2 approved, 1 rejected', in decision order, failures last."""
    n = Counter(r["decision"] for r in rows)
    parts = [f"{n[d]} {COUNT_WORDS[d]}" for d in DECISION_ORDER if n[d]]
    if n[None]:
        parts.append(f"{n[None]} {NOT_PROCESSED}")
    return f"{len(rows)} run: {', '.join(parts)}"


def _text(value) -> str:
    """Text for inside an HTML element: <, > and & escaped (quotes are only special inside attributes)."""
    return html.escape("" if value is None else str(value), quote=False)


def summary_card() -> None:
    """What the last Run all new did, one line per invoice."""
    rows = st.session_state.get("batch")
    if not rows:
        return
    with st.container(key="card-batch"):
        card_title("Batch results")
        lines = [f"<div><b>{_text(counts(rows))}</b></div>"]
        for r in rows:
            if r["decision"]:
                badge = decision_chip(r["decision"])
                about = " · ".join(_text(x) for x in (r["vendor"], r["invoice_number"]) if x)
                about += f" · {usd(r['total'])}" if r["total"] is not None else ""
            else:
                badge, about = chip("Not processed", muted=True), _text(r["problem"])
            lines.append(f'<div style="margin-top:6px">{badge} {_text(r["name"])}<br>'
                         f'<span style="color:#667085;font-size:0.85em">{about}</span></div>')
        st.markdown("".join(lines), unsafe_allow_html=True)
        st.caption("Choose an invoice on the left to see its full decision.")
