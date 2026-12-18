"""The Email source of Process invoice: the account's own address and how to forward to it from the company's AP
mailbox, Check mail, the emails that arrived (each led by whether it was processed), and the new ones for Run all
new."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo
from email.utils import parseaddr

import streamlit as st

from engine import company_data, inbox, mailbox

from .batch import Job

PACIFIC = ZoneInfo("America/Los_Angeles")    # times are shown in the demo company's time (San Francisco)
BODY_LINES = 6                                    # lines of the email shown above the preview
FORWARDING_STEPS = """**Gmail**
1. Settings → See all settings → **Forwarding and POP/IMAP** → Add a forwarding address: `{address}`.
2. Gmail sends a confirmation code to that address. Click **Check mail** here and type the code into Gmail.
3. Search for `has:attachment filename:pdf` → Create filter → **Forward it to** `{address}`.

**Outlook**
1. Settings → Mail → **Rules** → Add new rule.
2. Condition: **Has attachment**. Action: **Forward to** `{address}`.

In Microsoft 365, an admin may need to allow forwarding outside the company."""


def _when(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone(PACIFIC).strftime("%d %b %H:%M")
    except (TypeError, ValueError):
        return ""


def _who(sender: str | None) -> str:
    name, address = parseaddr(sender or "")
    return name or address or "Unknown sender"


def _label(item: dict) -> str:
    """One line per email, led by whether it was processed (a long line is cut at the end): then when, who,
    subject and which PDF."""
    status = (f"Forwarding code {item['forwarding_code']}" if item.get("forwarding_code")
              else item["note"] or item["status"])
    if item["sample"]:
        return " · ".join([status, "Sample", _who(item["sender"]), item["subject"]])
    parts = [status, _when(item["received_at"]), _who(item["sender"]), item["subject"] or "(no subject)"]
    return " · ".join(parts + ([item["file_name"]] if item["file_name"] else []))


def _counts(items: list[dict]) -> str | None:
    """'4 new · 1 processed' for the emails that arrived with a PDF (not the samples), or None when there are none."""
    received = [i for i in items if not i["sample"] and i["file_hash"] and not i["note"]]
    if not received:
        return None
    new = sum(i["status"] == "New" for i in received)
    return f"{new} new · {len(received) - new} processed"


def _email_of(item: dict) -> dict:
    """What a run needs to know about the email a PDF came with."""
    return {"sender": item["sender"], "subject": item["subject"], "received_at": item["received_at"],
            "po_refs": item["po_refs"]}


def new_jobs(db) -> list[Job]:
    """Every received email whose PDF hasn't been processed yet, newest first, for Run all new. The PDFs are read
    from the database only when the run reaches them."""
    return [Job(item["file_name"], _email_of(item), lambda key=item["key"]: inbox.pdf(db, key))
            for item in inbox.unprocessed(db)]


def _check(db, code: str) -> None:
    """Check the mailbox once when Email is first opened in a session, and whenever Check mail is clicked."""
    checked = f"mail_checked_{code}"
    clicked = st.button("Check mail", icon=":material/refresh:", key="check_mail")
    if clicked or checked not in st.session_state:
        with st.spinner("Checking mail..."):
            st.session_state["mail_problem"] = inbox.check(db)
        st.session_state[checked] = datetime.now(PACIFIC).strftime("%H:%M")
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
        st.markdown("**Your goodinvoice address**")
        st.code(address, language=None)
        ap_email = company_data.company(db)["ap_email"]
        if ap_email:
            st.caption(f"Forward invoices from {ap_email} to this address. Vendors keep sending to {ap_email}.")
        else:
            st.caption("Set your AP mailbox to forward invoices here; vendors keep sending to the address they know. "
                       "Add your AP email in Settings.")
        with st.expander("Set up forwarding", icon=":material/forward_to_inbox:"):
            st.markdown(FORWARDING_STEPS.format(address=address))
        st.caption("Emails go to a shared demo mailbox. Don't send confidential documents.")
        _check(db, code)
    else:
        st.info(inbox.NOT_SET_UP, icon=":material/mail:")

    items = {item["key"]: item for item in inbox.items(db)}
    if not items:
        st.caption("No emails yet. Forward an invoice to the address above, then click Check mail.")
        return None, None, None
    counted = _counts(list(items.values()))
    if counted:
        st.caption(counted)
    key = st.selectbox("Email", list(items), format_func=lambda k: _label(items[k]), key="email_item",
                       label_visibility="collapsed")
    item = items[key]
    body = "\n".join((item["body"] or "").strip().splitlines()[:BODY_LINES])
    st.text(f"From: {item['sender']}\nSubject: {item['subject']}\n\n{body}")      # plain text, never HTML
    if item["forwarding_code"]:     # Gmail asking to confirm the AP mailbox's forwarding: the person needs the code
        st.success(f"Gmail forwarding code: {item['forwarding_code']}. Type it into Gmail to finish setting up "
                   "forwarding.", icon=":material/key:")
        return None, None, None
    if item["note"]:
        st.info(item["note"], icon=":material/info:")
        return None, None, None
    # emails anyone can send are uploads by another route: the same passcode applies (sample emails never need it)
    if not item["sample"] and not passcode_ok():
        return None, None, None
    return inbox.pdf(db, key), item["file_name"], _email_of(item)
