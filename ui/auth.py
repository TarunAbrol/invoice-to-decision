"""Who is using the app.

With Supabase configured (SUPABASE_DB_URL, SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY in the app's secrets),
everyone signs in first: with email and password, or Try the demo as a guest. The browser remembers the sign-in
with our own cookie (gi_session, 30 days); nothing goes in the URL. Without those settings the app runs in local
mode: no sign-in page, and a workspace of its own.
"""
from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from engine import accounts, pg_seed, settings, teams
from engine import db as database
from engine.supabase_auth import AuthFailed, SupabaseAuth
from ui import state

COOKIE = "gi_session"
SETTINGS = ("SUPABASE_DB_URL", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY")


@dataclass(frozen=True)
class SignedIn:
    kind: str                     # local, guest or password
    name: str                     # what the account menu shows
    workspace: object             # where this person's data lives: a local SQLite file or db.Tenant
    account_id: str | None = None
    actor: teams.Actor | None = None     # the person in their company (None in local mode)

    @property
    def role(self) -> str:
        """admin or clerk. Local mode is one person, who can do everything."""
        return self.actor.role if self.actor else "admin"

    @property
    def company_id(self) -> str | None:
        return self.actor.company_id if self.actor else None


def supabase_settings() -> dict | None:
    """The three Supabase settings, or None when any is missing (local mode)."""
    values = {name: settings.get_setting(name) for name in SETTINGS}
    return values if all(values.values()) else None


def make_client() -> SupabaseAuth:
    """The Supabase Auth client (tests replace this with a fake)."""
    conf = supabase_settings()
    return SupabaseAuth(conf["SUPABASE_URL"], conf["SUPABASE_PUBLISHABLE_KEY"])


@st.cache_resource(show_spinner=False)
def _connect(dsn: str):
    """One pool of connections per server, opened once; Streamlit keeps it when the app's code is reloaded."""
    pool = database.open_pool(dsn)
    database.configure_postgres(dsn, pool)
    pg_seed.ensure_demo_rows()
    return pool


def prepare_database() -> None:
    """Connect to Supabase and load the demo company if it's missing (once per server); remove guests idle for
    a week (at most hourly). Does nothing in local mode."""
    conf = supabase_settings()
    if conf:
        dsn = conf["SUPABASE_DB_URL"]
        # on every run: a code update re-imports the engine, which then forgets the database until told again
        database.configure_postgres(dsn, _connect(dsn))
        pg_seed.delete_idle_guests()


def gate() -> SignedIn:
    """The signed-in person. Shows the sign-in page (and stops the run) until someone signs in."""
    if not supabase_settings():
        return SignedIn("local", "Local workspace", state.workspace_db())
    _apply_cookie_change()
    account = st.session_state.get("account") or _restore_from_cookie()
    if not account:
        _sign_in_page()
        st.stop()
    # read on every run, so a new role or a removal applies on the person's next click
    actor = teams.actor_for(account)
    return SignedIn(account["kind"], actor.name, database.Tenant(account["id"], actor.name, actor.role),
                    account["id"], actor)


def sign_out() -> None:
    """End this session everywhere: the session row is deleted, so the cookie stops working too."""
    accounts.revoke(st.session_state.get("session_token"))
    for key in ("account", "session_token"):
        st.session_state.pop(key, None)
    st.session_state["cookie_change"] = ""     # cleared from the browser on the next run
    st.rerun()


# ---------------- the cookie ----------------
def account_from_cookies(cookies: dict) -> dict | None:
    """The account the browser's session cookie belongs to, or None."""
    return accounts.account_for_token(cookies.get(COOKIE))


def _restore_from_cookie() -> dict | None:
    try:
        cookies = dict(st.context.cookies)
    except Exception:   # no browser request to read (tests, scripts)
        cookies = {}
    account = account_from_cookies(cookies)
    if account:
        st.session_state.update(account=account, session_token=cookies[COOKIE])
    return account


def _apply_cookie_change() -> None:
    """Write (or clear) the session cookie in the browser. Streamlit can't set cookies from Python, so a tiny
    script does it; the token only contains URL-safe characters."""
    change = st.session_state.pop("cookie_change", None)
    if change is None:
        return
    max_age = accounts.SESSION_DAYS * 86400 if change else 0
    st.html(f"<script>document.cookie = '{COOKIE}={change}; Max-Age={max_age}; Path=/; Secure; SameSite=Lax';"
            "</script>", unsafe_allow_javascript=True)


def _start(account: dict, token: str) -> None:
    st.session_state.update(account=account, session_token=token, cookie_change=token)
    st.rerun()


# ---------------- the sign-in page ----------------
def _sign_in_page() -> None:
    _, middle, _ = st.columns([1, 1.3, 1])
    with middle:
        st.title("Invoice to Decision")
        st.caption("Check supplier invoices against your purchase orders.")
        sign_in, create = st.tabs(["Sign in", "Create account"])
        with sign_in:
            _sign_in_form()
        with create:
            create_account_form("create")
        st.divider()
        if st.button("Try the demo", key="try_demo", icon=":material/play_arrow:", width="stretch"):
            account, token = accounts.create_guest()
            _start(account, token)
        st.caption("Explore with sample data, no account needed. Password reset is not yet available.")


def _sign_in_form() -> None:
    with st.form("signin", border=False):
        email = st.text_input("Email", key="signin_email", autocomplete="email")
        password = st.text_input("Password", type="password", key="signin_password", autocomplete="current-password")
        if st.form_submit_button("Sign in", key="signin_submit", type="primary", width="stretch"):
            try:
                user = make_client().sign_in(email, password)
            except AuthFailed as error:
                st.error(str(error))
                return
            account = accounts.password_account(user["user_id"], user["email"])
            _start(account, accounts.create_session(account["id"]))


def create_account_form(key: str, guest_id: str | None = None) -> None:
    """Email + password sign-up. A guest who signs up keeps their work (pass guest_id)."""
    with st.form(f"{key}_form", border=False):
        email = st.text_input("Email", key=f"{key}_email", autocomplete="email")
        password = st.text_input("Password", type="password", key=f"{key}_password", autocomplete="new-password",
                                 help="At least 8 characters.")
        if st.form_submit_button("Create account", key=f"{key}_submit", type="primary", width="stretch"):
            try:
                user = make_client().sign_up(email, password)
            except AuthFailed as error:
                st.error(str(error))
                return
            account = accounts.password_account(user["user_id"], user["email"], guest_id=guest_id)
            _start(account, accounts.create_session(account["id"]))
