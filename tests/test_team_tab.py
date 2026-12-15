"""Settings → Team and the Clerk's Settings, driven like a person would. The team lives in the shared tables
(the local shared.db here), so the Team section is rendered on its own for a signed-in person."""
from streamlit.testing.v1 import AppTest

from engine import accounts, store, teams


def _team_page(account_id):
    from engine import shared, teams
    from ui import auth
    from ui.tabs import team

    with shared.connect() as c:
        account = c.execute("SELECT id, kind, email, display_name FROM accounts WHERE id = ?", (account_id,)).fetchone()
    actor = teams.actor_for(account)
    team.render(auth.SignedIn(account["kind"], actor.name, None, account["id"], actor))


def team_page(account_id) -> AppTest:
    app = AppTest.from_function(_team_page, args=(account_id,), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def admin_and_clerk():
    asha = accounts.password_account("auth-asha", "asha@company.example")
    teams.invite(teams.actor_for(asha), "ben@company.example", "clerk")
    ben = accounts.password_account("auth-ben", "ben@company.example")
    return asha, ben


def test_an_admin_invites_a_clerk_from_settings():
    asha = accounts.password_account("auth-asha", "asha@company.example")
    app = team_page(asha["id"])
    app.text_input(key="invite_email").input("ben@company.example")
    app.selectbox(key="invite_role").set_value("clerk")
    next(b for b in app.button if b.key == "invite_submit").click().run()
    assert any("ben@company.example" in s.value and "7 days" in s.value for s in app.success)
    [pending] = teams.pending_invites(teams.actor_for(asha).company_id)
    assert (pending["email"], pending["role"]) == ("ben@company.example", "clerk")

    app.run()
    next(b for b in app.button if b.key == f"cancel-{pending['id']}").click().run()
    assert teams.pending_invites(teams.actor_for(asha).company_id) == []


def test_an_admin_makes_a_clerk_an_admin_and_removes_them():
    asha, ben = admin_and_clerk()
    app = team_page(asha["id"])
    app.selectbox(key=f"role-{ben['id']}").set_value("admin").run()
    assert teams.actor_for(ben).is_admin
    next(b for b in app.button if b.key == f"remove-{ben['id']}").click().run()
    assert [p["name"] for p in teams.members(teams.actor_for(asha).company_id)] == ["asha@company.example"]


def test_the_last_admin_cannot_step_down():
    asha, _ = admin_and_clerk()
    app = team_page(asha["id"])
    app.selectbox(key=f"role-{asha['id']}").set_value("clerk").run()
    assert any("at least one Admin" in e.value for e in app.error)
    assert teams.actor_for(asha).is_admin
    assert app.selectbox(key=f"role-{asha['id']}").value == "admin"           # the screen shows the real role


def test_a_clerk_sees_the_team_but_cannot_change_it():
    _, ben = admin_and_clerk()
    app = team_page(ben["id"])
    assert any("asha@company.example" in m.value for m in app.markdown)
    assert not app.text_input and not app.selectbox
    assert not [b for b in app.button if b.key and b.key.startswith(("remove-", "cancel-"))]
    assert any("Only an Admin" in c.value for c in app.caption)


def test_a_guest_is_asked_to_create_an_account_to_invite():
    guest, _ = accounts.create_guest()
    app = team_page(guest["id"])
    assert any("Create an account to invite teammates" in c.value for c in app.caption)
    assert not app.text_input


def _clerk_settings(path):
    from pathlib import Path

    from ui.tabs import settings

    class ClerkWorkspace(type(Path())):
        role = "clerk"

    settings.render(ClerkWorkspace(path))


def test_a_clerk_sees_settings_read_only(fresh_db):
    app = AppTest.from_function(_clerk_settings, args=(str(fresh_db),), default_timeout=30)
    app.run()
    assert not app.exception
    assert any("Only an Admin can change settings" in i.value for i in app.info)
    keys = {w.key for w in list(app.button) + list(app.text_input) + list(app.slider)}
    assert not keys & {"company_save", "import_run", "use_demo", "reset_workspace", "company_name"}
    assert not [s for s in app.slider if "tolerance" in s.label.lower()]
    assert store.runs(fresh_db) == []
