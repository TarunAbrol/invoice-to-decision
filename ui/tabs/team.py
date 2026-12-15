"""Settings → Team: who works in this company, and as what (SPEC 17).

An Admin invites a teammate by email with a role, changes roles, removes people and cancels invites. The app
sends no email: the Admin tells the teammate to create an account (or sign in) with that address within 7 days.
A Clerk sees the team; a guest is asked to create an account first; a local workspace has no team.
"""
from __future__ import annotations

import streamlit as st

from engine import teams

from ..components import card_title, esc, nice_date


def render(who) -> None:
    if who is None or who.actor is None:          # local mode: one person, no accounts
        return
    with st.container(key="card-settings-team"):
        card_title("Team")
        if who.kind == "guest":
            st.caption("Create an account to invite teammates. A guest company is removed after a week unused.")
            return
        _flash()
        if not who.actor.is_admin:
            st.caption("Only an Admin can invite people or change roles.")
        _members(who)
        if who.actor.is_admin:
            _invite(who)
            _pending(who)


def _flash() -> None:
    """The outcome of the last change, kept across the rerun that shows it."""
    error = st.session_state.pop("team_error", None)
    if error:
        st.error(error, icon=":material/error:")


def _change_role(actor, account_id: str, key: str, was: str) -> None:
    """Runs before the page is drawn, so a refused change can put the selector back on the real role."""
    try:
        teams.set_role(actor, account_id, st.session_state[key])
    except (ValueError, teams.NotAllowed) as error:
        st.session_state[key] = was
        st.session_state["team_error"] = str(error)


def _members(who) -> None:
    for person in teams.members(who.company_id):
        name, left, right = st.columns([0.55, 0.25, 0.2], vertical_alignment="center")
        you = " (you)" if person["account_id"] == who.account_id else ""
        email = f" · {esc(person['email'])}" if person["email"] and person["email"] != person["name"] else ""
        name.markdown(f"**{esc(person['name'])}**{you}{email}")
        if not who.actor.is_admin:
            left.markdown(teams.ROLE_LABELS[person["role"]])
            continue
        key = f"role-{person['account_id']}"
        left.selectbox("Role", teams.ROLES, index=teams.ROLES.index(person["role"]), key=key,
                       format_func=teams.ROLE_LABELS.get, label_visibility="collapsed",
                       on_change=_change_role, args=(who.actor, person["account_id"], key, person["role"]))
        # removing yourself would lock you out mid-click: another Admin does it
        if not you and right.button("Remove", key=f"remove-{person['account_id']}", icon=":material/person_remove:"):
            try:
                teams.remove_member(who.actor, person["account_id"])
            except (ValueError, teams.NotAllowed) as error:
                st.session_state["team_error"] = str(error)
            st.rerun()


def _invite(who) -> None:
    st.markdown('<div class="itd-section">Invite a teammate</div>', unsafe_allow_html=True)
    with st.form("invite_form", border=False):
        email_col, role_col = st.columns([0.65, 0.35])
        email = email_col.text_input("Email", key="invite_email", placeholder="ben@company.example")
        role = role_col.selectbox("Role", ("clerk", "admin"), key="invite_role", format_func=teams.ROLE_LABELS.get)
        st.caption("Clerk: processes invoices and adds notes. Admin: also clears the review queue and changes "
                   "Settings.")
        if not st.form_submit_button("Invite", key="invite_submit", type="primary"):
            return
    try:
        sent = teams.invite(who.actor, email, role)
    except (ValueError, teams.NotAllowed) as error:
        st.error(str(error), icon=":material/error:")
        return
    st.success(f"Invited {sent['email']} as {teams.ROLE_LABELS[sent['role']]}. Tell them to create an account, or "
               f"sign in, with this email within {teams.INVITE_DAYS} days.", icon=":material/check_circle:")


def _pending(who) -> None:
    invites = teams.pending_invites(who.company_id)
    if not invites:
        return
    st.markdown('<div class="itd-section">Waiting to join</div>', unsafe_allow_html=True)
    for invite in invites:
        text, button = st.columns([0.8, 0.2], vertical_alignment="center")
        text.caption(f"{invite['email']} · {teams.ROLE_LABELS[invite['role']]} · invited by "
                     f"{invite['invited_by'] or 'an Admin'} · until {nice_date(invite['expires_at'])}")
        if button.button("Cancel", key=f"cancel-{invite['id']}"):
            try:
                teams.cancel_invite(who.actor, invite["id"])
            except teams.NotAllowed as error:
                st.session_state["team_error"] = str(error)
            st.rerun()
