"""The app as pages: nothing in the URL, every page opens, and Settings changes the company the checks use."""
import pytest
from streamlit.testing.v1 import AppTest

from engine import company_data, gst, workspace
from ui import state

from conftest import ROOT

PAGES = ["process", "review", "insights", "suppliers", "settings", "how"]
ACME_GSTIN = "27AAACA1234B1Z" + gst.checksum_char("27AAACA1234B1Z")


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "WORKSPACES", tmp_path)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.run()
    return app


def open_page(app, name):
    app.switch_page(f"ui/pages/{name}.py").run()
    assert not app.exception, app.exception
    return app


def test_the_url_carries_no_workspace_id(app):
    assert not app.exception
    assert "ws" not in app.query_params
    assert workspace.valid_id(app.session_state["workspace_id"])


def test_a_forged_workspace_cookie_is_refused():
    assert state.workspace_from_cookies({state.COOKIE: "../../secrets"}) is None
    assert state.workspace_from_cookies({state.COOKIE: "abcd1234"}) == "abcd1234"
    assert state.workspace_from_cookies({}) is None


@pytest.mark.parametrize("name", PAGES)
def test_every_page_opens(app, name):
    open_page(app, name)


def test_settings_changes_the_company_the_checks_use(app):
    open_page(app, "settings")
    app.text_input(key="company_name").input("Acme Traders Pvt Ltd")
    app.text_input(key="company_gstin").input(ACME_GSTIN)
    app.button(key="company_save").click().run()
    assert not app.exception and not app.error
    db = workspace.db_path(app.session_state["workspace_id"])
    assert company_data.company(db)["name"] == "Acme Traders Pvt Ltd"


def test_a_bad_company_gstin_is_explained_and_changes_nothing(app):
    open_page(app, "settings")
    app.text_input(key="company_name").input("Acme Traders Pvt Ltd")
    app.text_input(key="company_gstin").input("27AAACA1234B1Z0")
    app.button(key="company_save").click().run()
    assert any("not a valid GSTIN" in e.value for e in app.error)
    db = workspace.db_path(app.session_state["workspace_id"])
    assert company_data.company(db)["name"] == "Wide World Importers India Pvt Ltd"
