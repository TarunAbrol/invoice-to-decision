"""Work queue: invoices waiting for a person (REVIEW, HOLD, and REJECTs whose vendor email isn't sent yet).

Each item shows the decision, why, the next action and the invoice, with a form to resolve it. Every
action needs a reason; releasing a HOLD also needs the confirmation that the vendor was called on the
number in the vendor master.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from engine import queue
from engine.config import INVOICES
from engine.reader import file_sha256

from ..components import decision_card, empty_state, esc, first_page_image, inr, nice_date
from ..theme import DECISION_STYLE

QUEUE_ORDER = ["HOLD", "REVIEW", "REJECT"]
ICONS = {"HOLD": "lock", "REVIEW": "rate_review", "REJECT": "block"}
DONE_TEXT = {
    "approve": "Approved and added to the ledger.", "reject": "Rejected. Send the vendor the email below.",
    "approve_partial": "Partly approved: what's left on the PO is in the ledger; the excess is held.",
    "keep_hold": "Still on hold; your note is logged.", "release": "Released and added to the ledger.",
    "reject_fraud": "Rejected as fraud.", "mark_email_sent": "Marked as sent.",
}


@st.cache_data(show_spinner=False)
def _sample_paths() -> dict[str, str]:
    """Sample invoices by content hash, so a preview is only shown for the exact file that was processed."""
    return {file_sha256(p.read_bytes()): str(p) for p in Path(INVOICES).glob("*.pdf")}


def _preview(file_hash: str | None) -> None:
    path = _sample_paths().get(file_hash or "")
    image = first_page_image(Path(path).read_bytes()) if path else None
    if image:
        st.image(image, width="stretch")
    else:
        st.caption("Preview isn't kept for uploaded files.")


def _counts(items: list[dict]) -> None:
    counts = queue.counts(items)
    cols = st.columns(len(QUEUE_ORDER))
    for col, decision in zip(cols, QUEUE_ORDER):
        label = {"REJECT": "Rejected, email not sent"}.get(decision, DECISION_STYLE[decision]["label"])
        col.metric(label, counts.get(decision, 0), border=True)


def _flash() -> None:
    """The outcome of the last action (the item itself has left the queue by now)."""
    done = st.session_state.pop("queue_done", None)
    if not done:
        return
    st.success(f"#{done['run_id']}: {DONE_TEXT[done['action']]}", icon=":material/check_circle:")
    if done.get("email"):
        st.code(done["email"], language=None, wrap_lines=True)


def _history(item: dict) -> None:
    if not item["resolutions"]:
        return
    st.markdown('<div class="itd-section">Earlier notes</div>', unsafe_allow_html=True)
    for r in item["resolutions"]:
        st.caption(f"{nice_date(r['created_at'])} · {queue.ACTION_LABELS[r['action']]}: {r['reason']}")


def _form(db: Path, item: dict) -> None:
    run_id, actions = item["run_id"], item["actions"]
    with st.form(key=f"form-{run_id}", border=False):
        action = st.radio("Action", actions, key=f"action-{run_id}", horizontal=True,
                          format_func=lambda a: queue.ACTION_LABELS[a])
        over = queue.over_billing(item["result"])
        if over:
            st.caption(f"Approve partial approves only the {inr(over['data']['remaining'])} left on the PO; "
                       f"the {inr(over['data']['over_by'])} excess stays unpaid.")
        reason = st.text_area("Reason", key=f"reason-{run_id}", max_chars=500, height=80,
                              placeholder="Why? (at least 5 characters; kept in the audit trail)")
        confirmed = False
        if "release" in actions:
            confirmed = st.checkbox(queue.RELEASE_CONFIRMATION, key=f"confirm-{run_id}")
        if not st.form_submit_button("Submit", type="primary", key=f"submit-{run_id}"):
            return
    try:
        queue.resolve(db, run_id, action, reason, confirmed_call=confirmed)
    except ValueError as e:
        st.error(str(e), icon=":material/error:")
        return
    email = item["result"].get("message") if action in ("reject", "mark_email_sent") else None
    st.session_state["queue_done"] = {"run_id": run_id, "action": action, "email": email}
    st.rerun()


def render(db: Path) -> None:
    items = queue.open_items(db)
    _counts(items)
    _flash()
    if not items:
        with st.container(key="card-queue-empty"):
            empty_state("Nothing waiting for a person. Invoices sent for review, put on hold, or rejected "
                        "with a vendor email to send will appear here.")
        return
    items.sort(key=lambda i: (QUEUE_ORDER.index(i["decision"]), i["run_id"]))
    for item in items:
        style = DECISION_STYLE[item["decision"]]
        title = (f"{style['label']} · #{item['run_id']} · {item['vendor'] or 'Unknown vendor'} · "
                 f"{item['invoice_number'] or 'no invoice number'} · {inr(item['total'])}")
        with st.expander(title, icon=f":material/{ICONS[item['decision']]}:"):
            left, right = st.columns([0.68, 0.32], gap="medium")
            with left:
                decision_card(item["result"])
                _history(item)
                st.markdown('<div class="itd-section">Resolve</div>', unsafe_allow_html=True)
                _form(db, item)
            with right:
                st.markdown(f'<div class="itd-section">{esc(item["file_name"])}</div>', unsafe_allow_html=True)
                _preview(item["file_hash"])
