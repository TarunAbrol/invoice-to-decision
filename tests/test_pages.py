"""The app as pages: nothing in the URL, every page opens, and Settings changes the company the checks use."""
import pytest
from streamlit.testing.v1 import AppTest

from engine import company_data, gst, store, workspace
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


# ---------------- a new email account: blank until it sets itself up ----------------
def make_blank(db):
    """What a new email account starts with in Supabase: no company and none of the demo data."""
    with store.conn(db) as c:
        for table in ("resolutions", "stages", "runs", "ledger", "po_lines", "purchase_orders", "vendors"):
            c.execute(f"DELETE FROM {table}")
        c.execute("INSERT INTO accounts (id, company_name, company_gstin, company_state, uses_own_data) "
                  "VALUES (1, '', '', '', 1) ON CONFLICT (id) DO UPDATE SET company_name = '', company_gstin = '', "
                  "company_state = '', uses_own_data = 1")


@pytest.fixture
def blank_app(app):
    make_blank(workspace.db_path(app.session_state["workspace_id"]))
    app.run()
    return app


def header_tagline(app):
    return next(m.value for m in app.markdown if 'class="itd-tagline"' in m.value)


def test_a_new_account_sees_no_invoices_until_it_is_set_up(blank_app):
    open_page(blank_app, "process")
    assert "sample" not in [s.key for s in blank_app.selectbox]
    assert not blank_app.file_uploader
    assert '<div class="itd-tagline">Accounts payable</div>' in header_tagline(blank_app)   # no company yet
    assert any("import your suppliers and purchase orders" in i.value for i in blank_app.info)
    assert [link.label for link in blank_app.page_link] == ["Go to Settings"]


@pytest.mark.parametrize("name", PAGES)
def test_every_page_opens_for_a_new_account(blank_app, name):
    open_page(blank_app, name)


def test_once_set_up_an_account_uploads_its_own_invoices_and_sees_no_samples(blank_app):
    db = workspace.db_path(blank_app.session_state["workspace_id"])
    company_data.set_company(db, "Acme Traders Pvt Ltd", ACME_GSTIN)
    assert company_data.import_own_data(db, company_data.VENDORS_TEMPLATE, company_data.POS_TEMPLATE) == []
    open_page(blank_app, "process")
    assert "sample" not in [s.key for s in blank_app.selectbox]
    assert blank_app.file_uploader
    assert "Acme Traders Pvt Ltd" in header_tagline(blank_app)
