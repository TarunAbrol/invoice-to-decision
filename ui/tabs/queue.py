"""Work queue: invoices waiting for a person (REVIEW, HOLD, and REJECTs whose vendor email isn't sent yet).

Each item shows the decision, why, who processed it, the trail of what people did, and the invoice, with a form
to act on it. An Admin resolves items; anyone can add a note, which leaves the item open. Every action needs a
reason; releasing a HOLD also needs the confirmation that the vendor was called on the
number in the vendor master. With an AI reader chosen, an item can also get an AI-drafted vendor email and,
when only the PO is missing, a suggested PO to accept.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from engine import company_data, compose, inbox, queue, teams
from engine.ai.assist import template_email
from engine.config import INVOICES, Policy
from engine.reader import file_sha256

from ..assist_panel import ai_draft, po_suggestion
from ..components import decision_card, empty_state, esc, first_page_image, send_button, usd, nice_date
from ..picker import selected_model_id
from ..theme import DECISION_STYLE

QUEUE_ORDER = ["HOLD", "REVIEW", "REJECT"]
ICONS = {"HOLD": "lock", "REVIEW": "rate_review", "REJECT": "block"}
DONE_TEXT = {
    "approve": "Approved and added to the ledger.", "reject": "Rejected. Send the vendor the email below.",
    "approve_partial": "Partly approved: what's left on the PO is in the ledger; the excess is held.",
    "keep_hold": "Still on hold; your note is logged.", "release": "Released and added to the ledger.",
    "reject_fraud": "Rejected as fraud.", "mark_email_sent": "Marked as sent.",
    "accept_suggestion": "Approved against the suggested PO and added to the ledger.",
    queue.NOTE: "Note added. The item stays open.",
}


@st.cache_data(show_spinner=False)
def _sample_paths() -> dict[str, str]:
    """Sample invoices by content hash, so a preview is only shown for the exact file that was processed."""
    return {file_sha256(p.read_bytes()): str(p) for p in Path(INVOICES).glob("*.pdf")}


def _preview(db: Path, file_hash: str | None) -> None:
    """The first page of a sample, or of a PDF kept from email; uploads are not stored, so they have none."""
    path = _sample_paths().get(file_hash or "")
    data = Path(path).read_bytes() if path else inbox.pdf_by_hash(db, file_hash)
    image = first_page_image(data) if data else None
    if image:
        st.image(image, width="stretch")
    else:
        st.caption("No preview for uploaded files.")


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
        send_button(done["email"], done.get("to", ""))


def _history(item: dict) -> None:
    if not item["resolutions"]:
        return
    st.markdown('<div class="itd-section">Trail</div>', unsafe_allow_html=True)
    for r in item["resolutions"]:
        who = f"{r['actor_name']} · " if r.get("actor_name") else ""
        st.caption(f"{nice_date(r['created_at'])} · {who}{queue.ACTION_LABELS[r['action']]}: {r['reason']}")


def _form(db: Path, item: dict, suggestion: dict | None, policy: Policy, ap_email: str) -> None:
    run_id = item["run_id"]
    # Accept suggestion is offered once there is a suggested PO that passed the rules check
    actions = [a for a in item["actions"] if a != "accept_suggestion" or suggestion]
    if teams.role_of(db) != "admin":
        actions = []
        st.caption("Only an Admin can approve, reject or release. You can add a note for them.")
    actions.append(queue.NOTE)
    with st.form(key=f"form-{run_id}", border=False):
        action = st.radio("Action", actions, key=f"action-{run_id}", horizontal=True,
                          format_func=lambda a: queue.ACTION_LABELS[a])
        over = queue.over_billing(item["result"])
        if over:
            st.caption(f"Approve partial approves only the {usd(over['data']['remaining'])} left on the PO; "
                       f"the {usd(over['data']['over_by'])} excess stays unpaid.")
        if suggestion:
            st.caption(f"Accept suggestion re-runs the PO and amount checks with {suggestion['po_number']} and "
                       "approves only if they all pass.")
        reason = st.text_area("Reason", key=f"reason-{run_id}", max_chars=500, height=80,
                              placeholder="Reason (at least 5 characters, recorded in the audit trail)")
        confirmed = False
        if "release" in actions:
            confirmed = st.checkbox(queue.RELEASE_CONFIRMATION, key=f"confirm-{run_id}")
        if not st.form_submit_button("Submit", type="primary", key=f"submit-{run_id}"):
            return
    po_number = suggestion["po_number"] if suggestion and action == "accept_suggestion" else None
    try:
        queue.resolve(db, run_id, action, reason, confirmed_call=confirmed, po_number=po_number, policy=policy)
    except (ValueError, teams.NotAllowed) as e:
        st.error(str(e), icon=":material/error:")
        return
    email = template_email(item["result"]) if action in ("reject", "mark_email_sent") else None
    st.session_state["queue_done"] = {"run_id": run_id, "action": action, "email": email,
                                      "to": compose.vendor_address(item["result"], ap_email)}
    st.rerun()


def render(db: Path, policy: Policy) -> None:
    items = queue.open_items(db)
    model_id = selected_model_id()
    ap_email = company_data.company(db)["ap_email"]
    _counts(items)
    _flash()
    if not items:
        with st.container(key="card-queue-empty"):
            empty_state("No invoices awaiting review.")
        return
    items.sort(key=lambda i: (QUEUE_ORDER.index(i["decision"]), i["run_id"]))
    for item in items:
        style = DECISION_STYLE[item["decision"]]
        title = (f"{style['label']} · #{item['run_id']} · {item['vendor'] or 'Unknown vendor'} · "
                 f"{item['invoice_number'] or 'no invoice number'} · {usd(item['total'])}")
        with st.expander(title, icon=f":material/{ICONS[item['decision']]}:"):
            left, right = st.columns([0.68, 0.32], gap="medium")
            with left:
                if item["processed_by"]:
                    st.caption(f"Processed by {item['processed_by']} on {nice_date(item['started_at'])}")
                decision_card(item["result"], ap_email)
                ai_draft(item["result"], f"qdraft-{item['run_id']}", model_id, ap_email)
                suggestion = po_suggestion(db, item, model_id, policy)
                _history(item)
                st.markdown('<div class="itd-section">Resolve</div>', unsafe_allow_html=True)
                _form(db, item, suggestion, policy, ap_email)
            with right:
                st.markdown(f'<div class="itd-section">{esc(item["file_name"])}</div>', unsafe_allow_html=True)
                _preview(db, item["file_hash"])
