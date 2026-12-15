"""Invoice to Decision: supplier invoice PDF in, reasoned accounts-payable decision out.

    streamlit run app.py

This file signs the person in and lays out the navigation. Each page is a small file in ui/pages/ that calls
its module in ui/tabs/; the decision engine is in engine/.
"""
from __future__ import annotations

import streamlit as st

from engine import company_data, teams
from engine.reader import ocr_available
from ui import auth, picker, theme
from ui.components import header

st.set_page_config(page_title="Invoice to Decision", page_icon=":material/receipt_long:", layout="wide")
theme.apply()
auth.prepare_database()
who = auth.gate()           # the sign-in page until someone signs in (none in local mode)

page = st.navigation({
    "Work": [
        st.Page("ui/pages/process.py", title="Process invoice", icon=":material/upload_file:", default=True),
        st.Page("ui/pages/review.py", title="Review", icon=":material/inbox:"),
        st.Page("ui/pages/insights.py", title="Insights", icon=":material/monitoring:"),
        st.Page("ui/pages/suppliers.py", title="Suppliers & POs", icon=":material/storefront:"),
    ],
    "Workspace": [
        st.Page("ui/pages/settings.py", title="Settings", icon=":material/settings:"),
        st.Page("ui/pages/how.py", title="How it works", icon=":material/help:"),
    ],
})


@st.dialog("Create your account")
def create_account() -> None:
    st.caption("Your processed invoices and settings move to the new account.")
    auth.create_account_form("upgrade", guest_id=who.account_id)


with st.sidebar:
    picker.sidebar_picker()
    st.divider()
    if who.kind == "local":
        st.caption("Local workspace")
    else:
        st.caption(f"Signed in as {who.name} · {teams.ROLE_LABELS[who.role]}")
        if who.kind == "guest" and st.button("Create account", icon=":material/person_add:", width="stretch"):
            create_account()
        if st.button("Sign out", icon=":material/logout:", width="stretch"):
            auth.sign_out()

header(picker.reader_label(picker.selected_model_id()), ocr_ok=ocr_available(),
       company=company_data.company(who.workspace)["name"])
if who.kind == "guest":
    st.caption(":material/info: Guest session. Create an account in the sidebar to save your work.")
page.run()
