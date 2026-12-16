"""The AI helpers on screen: "Draft with AI" below the template email, and a suggested PO in the work queue.

Both appear only when an AI reader is chosen in the picker; with None, the template email is all there is.
Neither can approve anything: a draft is text for a person to send, and a suggested PO is approved only
through the queue's Accept suggestion action, which re-runs the PO and amount checks.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from engine import compose, store
from engine.ai import assist
from engine.ai.base import AIReadError
from engine.config import Policy

from .components import send_button


def _stored_for_a_run(key) -> bool:
    """A stored draft ("draft-3-result", "qdraft-3-result") or suggestion ("suggestion-3"), not a button."""
    key = str(key)
    return (key.startswith(("draft-", "qdraft-")) and key.endswith("-result")) or key.startswith("suggestion-")


def forget_all() -> None:
    """Drop every stored draft and suggestion. Called on reset: run ids start again at #1, so a stored
    draft would otherwise appear under a different invoice."""
    for key in [k for k in st.session_state if _stored_for_a_run(k)]:
        del st.session_state[key]


def ai_draft(result: dict, key: str, model_id: str | None, ap_email: str = "") -> None:
    """A "Draft with AI" button for an invoice that needs the vendor, and the draft (or why there is none)."""
    if not model_id or not assist.vendor_reason(result):
        return
    shown = f"{key}-result"
    if st.button("Draft with AI", key=key, icon=":material/edit_note:"):
        with st.spinner("Drafting the email..."):
            try:
                st.session_state[shown] = assist.draft_vendor_email(model_id, assist.email_facts(result))
            except AIReadError as e:
                st.session_state[shown] = {"ok": False, "note": f"AI draft unavailable ({e}). Use the template."}
    draft = st.session_state.get(shown)
    if not draft:
        return
    if draft["ok"]:
        st.markdown(f'<div class="itd-section">{assist.AI_DRAFT_LABEL}</div>', unsafe_allow_html=True)
        st.code(draft["text"], language=None, wrap_lines=True)
        send_button(draft["text"], compose.vendor_address(result, ap_email))
    else:
        st.info(draft["note"], icon=":material/info:")


def _ask_for_suggestion(db: Path, item: dict, model_id: str, policy: Policy) -> dict | None:
    result = item["result"]
    vendor = {"vendor_id": result["vendor_id"], "vendor_name": item["vendor"]}
    with st.spinner("Asking the AI for a PO..."):
        try:
            return assist.suggest_po(model_id, result.get("fields") or {}, vendor, store.purchase_orders(db), policy)
        except AIReadError:
            return None


def po_suggestion(db: Path, item: dict, model_id: str | None, policy: Policy) -> dict | None:
    """For an invoice in review only because no PO matched: ask the AI for one and show it. Returns the
    suggestion (already checked by the rules) for the Accept suggestion action, or None."""
    run_id = item["run_id"]
    if not assist.needs_po(item["result"]):
        return None
    st.markdown('<div class="itd-section">Suggested PO</div>', unsafe_allow_html=True)
    if not model_id:
        st.caption("Choose an AI reader to get a suggested PO.")
        return None
    asked = f"suggestion-{run_id}"
    if asked not in st.session_state:
        if not st.button("Suggest a PO with AI", key=f"suggest-{run_id}", icon=":material/auto_awesome:"):
            return None
        st.session_state[asked] = _ask_for_suggestion(db, item, model_id, policy)
    suggestion = st.session_state[asked]
    if suggestion:
        st.info(f"Suggested: {suggestion['po_number']}. Reason: {suggestion['reason']}", icon=":material/lightbulb:")
    else:
        st.caption("No matching PO found.")
    return suggestion
