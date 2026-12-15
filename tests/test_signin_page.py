"""The sign-in page, driven like a person would, with Supabase Auth replaced by a fake that knows one user."""
import pytest
from streamlit.testing.v1 import AppTest

from engine import accounts, shared, teams, workspace
from engine.supabase_auth import AuthFailed
from ui import auth


def gated_app():
    import streamlit as st

    from ui import auth

    who = auth.gate()
    st.write(f"Signed in as {who.name} ({who.kind})")
    st.write(f"Role: {who.role}, works as {getattr(who.workspace, 'role', 'admin')}")


class FakeAuth:
    """Supabase Auth with one user: asha@example.com / right-password."""

    def sign_in(self, email, password):
        if (email, password) != ("asha@example.com", "right-password"):
            raise AuthFailed("Wrong email or password.")
        return {"user_id": "auth-asha", "email": email}

    def sign_up(self, email, password):
        return {"user_id": f"auth-{email}", "email": email}


@pytest.fixture
def supabase_mode(monkeypatch):
    for name in ("SUPABASE_DB_URL", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"):
        monkeypatch.setenv(name, f"test-{name.lower()}")
    monkeypatch.setattr(auth, "make_client", FakeAuth)


def open_page():
    app = AppTest.from_function(gated_app, default_timeout=30)
    app.run()
    return app


def sessions():
    with shared.connect() as c:
        return c.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]


def test_without_supabase_settings_there_is_no_sign_in_page(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    app = open_page()
    assert not app.exception
    assert any("Signed in as" in m.value and "(local)" in m.value for m in app.markdown)
    assert not app.text_input


def test_the_sign_in_page_offers_email_and_the_demo(supabase_mode):
    app = open_page()
    assert not app.exception
    labels = [b.label for b in app.button]
    assert "Try the demo" in labels
    assert {t.label for t in app.text_input} >= {"Email", "Password"}
    assert not any("Signed in as" in m.value for m in app.markdown)


def test_a_wrong_password_shows_a_plain_error_and_signs_nobody_in(supabase_mode):
    app = open_page()
    app.text_input(key="signin_email").input("asha@example.com")
    app.text_input(key="signin_password").input("wrong-password")
    app.button(key="signin_submit").click().run()
    assert [e.value for e in app.error] == ["Wrong email or password."]
    assert sessions() == 0 and "account" not in app.session_state


def test_the_right_password_signs_in(supabase_mode):
    app = open_page()
    app.text_input(key="signin_email").input("asha@example.com")
    app.text_input(key="signin_password").input("right-password")
    app.button(key="signin_submit").click().run()
    assert not app.exception
    assert any(m.value == "Signed in as asha@example.com (password)" for m in app.markdown)
    assert sessions() == 1


def test_trying_the_demo_signs_in_as_a_guest(supabase_mode):
    app = open_page()
    app.button(key="try_demo").click().run()
    assert any(m.value == "Signed in as Guest (guest)" for m in app.markdown)
    assert sessions() == 1


def test_a_session_cookie_signs_in_without_the_page():
    account, token = accounts.create_guest()
    assert auth.account_from_cookies({auth.COOKIE: token})["id"] == account["id"]
    assert auth.account_from_cookies({}) is None and auth.account_from_cookies({auth.COOKIE: "forged"}) is None


class FakePool:
    def close(self):
        pass


def test_a_code_reload_keeps_the_supabase_connection(monkeypatch):
    """Streamlit re-imports the app's modules when its code changes, which resets the engine's connection
    settings; the next run must reattach the pool it keeps, not fall back to local files (or open another)."""
    from engine import db, pg_seed

    pool, opened = FakePool(), []
    monkeypatch.setattr(auth, "supabase_settings", lambda: {"SUPABASE_DB_URL": "postgresql://test"})
    monkeypatch.setattr(db, "open_pool", lambda dsn: opened.append(dsn) or pool, raising=False)
    monkeypatch.setattr(pg_seed, "ensure_demo_rows", lambda: None)
    monkeypatch.setattr(pg_seed, "delete_idle_guests", lambda: None)
    auth._connect.clear()
    try:
        auth.prepare_database()
        monkeypatch.setattr(db, "_dsn", None)      # what a fresh import of engine/db.py starts with
        monkeypatch.setattr(db, "_pool", None)
        auth.prepare_database()
        assert db.postgres_configured()
        assert db._get_pool() is pool and opened == ["postgresql://test"]
    finally:
        db.configure_postgres(None)
        auth._connect.clear()


def test_an_invited_clerk_signs_in_as_a_clerk_and_a_role_change_applies_at_once(supabase_mode):
    admin = teams.actor_for(accounts.password_account("auth-boss", "boss@company.example"))
    teams.invite(admin, "asha@example.com", "clerk")
    app = open_page()
    app.text_input(key="signin_email").input("asha@example.com")
    app.text_input(key="signin_password").input("right-password")
    app.button(key="signin_submit").click().run()
    assert any(m.value == "Role: clerk, works as clerk" for m in app.markdown)
    asha = app.session_state["account"]["id"]
    teams.set_role(admin, asha, "admin")
    app.run()                                                  # the next page load sees the new role
    assert any(m.value == "Role: admin, works as admin" for m in app.markdown)
