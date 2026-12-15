"""The Email source of Process invoice: the account's own address, Check mail, and the emails that arrived."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parseaddr

import streamlit as st

from engine import inbox, mailbox

IST = timezone(timedelta(hours=5, minutes=30))    # times are shown in India time
BODY_LINES = 6                                    # lines of the email shown above the preview


def _when(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone(IST).strftime("%d %b %H:%M")
    except (TypeError, ValueError):
        return ""


def _who(sender: str | None) -> str:
    name, address = parseaddr(sender or "")
    return name or address or "Unknown sender"


def _label(item: dict) -> str:
    """One line per email: when, who, subject, which PDF, and whether it was processed."""
    status = item["note"] or item["status"]
    if item["sample"]:
        return " · ".join(["Sample", _who(item["sender"]), item["subject"], status])
    parts = [_when(item["received_at"]), _who(item["sender"]), item["subject"] or "(no subject)"]
    return " · ".join(parts + ([item["file_name"]] if item["file_name"] else []) + [status])


def _check(db, code: str) -> None:
    """Check the mailbox once when Email is first opened in a session, and whenever Check mail is clicked."""
    checked = f"mail_checked_{code}"
    clicked = st.button("Check mail", icon=":material/refresh:", key="check_mail")
    if clicked or checked not in st.session_state:
        with st.spinner("Checking mail..."):
            st.session_state["mail_problem"] = inbox.check(db)
        st.session_state[checked] = datetime.now(IST).strftime("%H:%M")
        st.session_state.pop("email_item", None)      # select the newest email again
    if st.session_state.get("mail_problem"):
        st.warning(st.session_state["mail_problem"], icon=":material/cloud_off:")
    st.caption(f"Checked {st.session_state[checked]}")


def choose(db, passcode_ok) -> tuple[bytes | None, str | None, dict | None]:
    """The chosen email's PDF, its file name and the email (for the run), or Nones when there is nothing to run.
    passcode_ok: shows the upload passcode box when one is set, and says whether it was entered correctly."""
    code = inbox.code(db)
    address = mailbox.address(code)
    if address:
        st.markdown("**Forward invoices to**")
        st.code(address, language=None)
        st.caption("Emails go to a shared demo mailbox. Don't send confidential documents.")
        _check(db, code)
    else:
        st.info(inbox.NOT_SET_UP, icon=":material/mail:")

    items = {item["key"]: item for item in inbox.items(db)}
    if not items:
        st.caption("No emails yet. Forward an invoice to the address above, then click Check mail.")
        return None, None, None
    key = st.selectbox("Email", list(items), format_func=lambda k: _label(items[k]), key="email_item",
                       label_visibility="collapsed")
    item = items[key]
    body = "\n".join((item["body"] or "").strip().splitlines()[:BODY_LINES])
    st.text(f"From: {item['sender']}\nSubject: {item['subject']}\n\n{body}")      # plain text, never HTML
    if item["note"]:
        st.info(item["note"], icon=":material/info:")
        return None, None, None
    # emails anyone can send are uploads by another route: the same passcode applies (sample emails never need it)
    if not item["sample"] and not passcode_ok():
        return None, None, None
    email = {"sender": item["sender"], "subject": item["subject"], "received_at": item["received_at"],
             "po_refs": item["po_refs"]}
    return inbox.pdf(db, key), item["file_name"], email
