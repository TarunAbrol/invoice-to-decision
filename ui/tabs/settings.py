"""Settings: your company, your data, the approval policy, model accuracy, resetting the workspace and the team.
Only an Admin changes them; a Clerk sees them read-only (the engine refuses a Clerk's change as well)."""
from __future__ import annotations

import streamlit as st

from engine import company_data, store, teams
from engine.config import Policy

from .. import assist_panel, session
from ..components import card_title, nice_date
from . import accuracy, team

MAX_CSV_BYTES = 5 * 1024 * 1024


def render(db, who=None) -> None:
    """who is the signed-in person (auth.SignedIn), for the Team section; None in local mode."""
    admin = teams.role_of(db) == "admin"
    if not admin:
        st.info("Only an Admin can change settings. You can see them here.", icon=":material/lock:")
    _company(db, admin)
    _data(db, admin)
    _policy(admin)
    with st.container(key="card-settings-accuracy"):
        accuracy.render()
    if admin:
        _reset(db)
    team.render(who)


def _company(db, admin: bool) -> None:
    current = company_data.company(db)
    with st.container(key="card-settings-company"):
        card_title("Your company")
        st.caption("Invoices must be billed to this name to pass the “Billed to us” check.")
        if current["updated_by"]:
            st.caption(f"Last changed by {current['updated_by']} on {nice_date(current['updated_at'])}.")
        if not admin:
            st.markdown(f"**{current['name'] or 'No name yet'}** · AP email: {current['ap_email'] or 'not set'}")
            return
        with st.form("company_form", border=False):
            name = st.text_input("Company name", value=current["name"], key="company_name")
            ap_email = st.text_input("AP email", value=current["ap_email"], key="company_ap_email",
                                     placeholder="ap@yourcompany.com",
                                     help="Where vendors send invoices. Process invoice → Email shows how to "
                                          "forward them to the app.")
            if st.form_submit_button("Save", key="company_save", type="primary"):
                try:
                    company_data.set_company(db, name, ap_email)
                except (ValueError, teams.NotAllowed) as error:
                    st.error(str(error))
                else:
                    st.toast("Company saved.", icon=":material/check_circle:")


def _csv_text(upload) -> str | None:
    if upload is None:
        return None
    if upload.size > MAX_CSV_BYTES:
        st.error(f"{upload.name} is larger than 5 MB.")
        return None
    return upload.getvalue().decode("utf-8-sig", errors="replace")


def _data(db, admin: bool) -> None:
    own = company_data.company(db)["uses_own_data"]
    with st.container(key="card-settings-data"):
        card_title("Your data")
        st.caption("Checks use your own suppliers and purchase orders." if own else
                   "Checks use the demo company's suppliers and purchase orders (Wide World Importers).")
        if not admin:
            return
        left, right = st.columns(2)
        left.download_button("vendors.csv template", company_data.VENDORS_TEMPLATE, "vendors.csv", "text/csv",
                             icon=":material/download:", width="stretch")
        right.download_button("purchase_orders.csv template", company_data.POS_TEMPLATE, "purchase_orders.csv",
                              "text/csv", icon=":material/download:", width="stretch")
        vendors_file = left.file_uploader("vendors.csv", type="csv", key="import_vendors")
        pos_file = right.file_uploader("purchase_orders.csv", type="csv", key="import_pos")
        st.caption("Importing replaces the suppliers and POs, and clears processed invoices.")
        if st.button("Import my data", key="import_run", type="primary", disabled=not (vendors_file and pos_file)):
            vendors_csv, pos_csv = _csv_text(vendors_file), _csv_text(pos_file)
            if vendors_csv is not None and pos_csv is not None:
                errors = company_data.import_own_data(db, vendors_csv, pos_csv)
                if errors:
                    st.error(f"Nothing was imported. Fix {'this' if len(errors) == 1 else 'these'} and try again:")
                    st.text("\n".join(errors[:25]) + (f"\n…and {len(errors) - 25} more." if len(errors) > 25 else ""))
                else:
                    _switched("Your suppliers and POs are in.")
        if own and st.button("Back to the demo company", key="use_demo", icon=":material/undo:"):
            company_data.use_demo_data(db)
            _switched("Back on the demo company.")


def _switched(message: str) -> None:
    session.forget_last_run()
    assist_panel.forget_all()
    st.toast(message, icon=":material/check_circle:")


def _kept(key: str, value):
    """Widget state is dropped when you leave a page, so each setting is kept under its own key as well."""
    if f"w_{key}" not in st.session_state:
        st.session_state[f"w_{key}"] = value
    return f"w_{key}"


def _policy(admin: bool) -> None:
    base = session.policy() if admin else Policy()
    with st.container(key="card-settings-policy"):
        card_title("Approval policy")
        if admin:
            _policy_controls(base)
        else:
            # a Clerk's invoices are checked with the standard policy
            st.caption(f"Over-billing tolerance {base.tolerance_pct:g}% up to ${base.tolerance_abs:,.0f}. Max invoice "
                       f"age {base.max_invoice_age_days} days.")
        left, mid, _ = st.columns(3)
        st.session_state["pace"] = left.slider("Live view pacing (s per stage)", 0.0, 1.5, step=0.05,
                                               key=_kept("pace", session.pace()))
        st.session_state["minutes_per_invoice"] = float(mid.number_input(
            "Minutes per invoice by hand", 1, 120, step=1, key=_kept("minutes", int(session.minutes_per_invoice())),
            help="Used for the hours-saved estimate on Insights."))


def _policy_controls(base: Policy) -> None:
    left, mid, right = st.columns(3)
    pct = left.slider("Over-billing tolerance (%)", 0.0, 5.0, step=0.5, key=_kept("tolerance_pct", base.tolerance_pct))
    cap = mid.number_input("Tolerance cap ($)", 0, 1000, step=5, key=_kept("tolerance_abs", int(base.tolerance_abs)))
    age = right.number_input("Max invoice age (days)", 30, 365, step=15, key=_kept("max_age", base.max_invoice_age_days))
    st.session_state["policy"] = Policy(tolerance_pct=pct, tolerance_abs=float(cap), max_invoice_age_days=int(age))


def _reset(db) -> None:
    with st.container(key="card-settings-reset"):
        card_title("Reset workspace")
        st.caption("Clears processed invoices and the work queue. Your company and data stay.")
        if st.button("Reset", key="reset_workspace", icon=":material/restart_alt:"):
            store.reset(db)
            _switched("Workspace reset.")
