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
    choose_source(blank_app, "Upload a PDF")                  # Email comes first for an account's own data
    assert blank_app.file_uploader
    assert "Acme Traders Pvt Ltd" in header_tagline(blank_app)


# ---------------- invoices by email (SPEC section 15) ----------------
from conftest import requires_tesseract  # noqa: E402
from engine import inbox  # noqa: E402


def choose_source(app, source):
    app.segmented_control(key="source").set_value(source).run()
    assert not app.exception, app.exception


def test_the_demo_company_shows_sample_emails_even_without_a_mailbox(app):
    open_page(app, "process")
    assert app.segmented_control(key="source").options == ["Sample invoice", "Email", "Upload a PDF"]
    choose_source(app, "Email")
    assert any("Email intake isn't set up on this server." in i.value for i in app.info)
    assert app.selectbox(key="email_item").value == "sample-1"
    app.selectbox(key="email_item").set_value("sample-4").run()        # "Invoice to follow": no PDF
    assert any("No PDF attached" in i.value for i in app.info)
    assert next(b for b in app.button if b.label == "Run process").disabled


@requires_tesseract
def test_a_sample_email_runs_end_to_end_with_its_po_from_the_email(app):
    open_page(app, "process")
    choose_source(app, "Email")
    app.selectbox(key="email_item").set_value("sample-2").run()
    assert any("Subject: Invoice GRD/2026/0087 against PO-2026-0022" in t.value for t in app.text)
    next(b for b in app.button if b.label == "Run process").click().run()
    assert not app.exception
    r = app.session_state["last"]
    assert (r["decision"], r["po_info"]["method"]) == ("APPROVE", "email")
    assert any("From email" in m.value for m in app.markdown)            # on the decision card


def test_with_a_mailbox_the_account_sees_its_address_and_checks_mail(app, monkeypatch):
    monkeypatch.setenv("INBOX_ADDRESS", "ap-inbox@example.com")
    monkeypatch.setenv("INBOX_APP_PASSWORD", "abcdefghijklmnop")
    checks = []
    monkeypatch.setattr(inbox, "check", lambda db, connect=None: checks.append(db) or None)
    open_page(app, "process")
    choose_source(app, "Email")
    code = inbox.code(workspace.db_path(app.session_state["workspace_id"]))
    assert any(c.value == f"ap-inbox+{code}@example.com" for c in app.code)
    assert len(checks) == 1                                              # checked once on opening Email
    app.run()
    assert len(checks) == 1                                              # not again on every rerun
    next(b for b in app.button if b.label == "Check mail").click().run()
    assert len(checks) == 2


def test_an_emailed_file_that_is_not_a_pdf_gets_a_plain_message(app):
    db = workspace.db_path(app.session_state["workspace_id"])
    from email.message import EmailMessage

    from engine import mail
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = "a@example.com", "x@example.com", "Invoice", "Tue, 15 Dec 2026 10:40:00 +0530"
    m.set_content("attached")
    m.add_attachment(b"this is not a pdf", maintype="application", subtype="pdf", filename="invoice.pdf")
    inbox.keep(db, "2001", mail.parse_email(m.as_bytes()))
    open_page(app, "process")
    choose_source(app, "Email")
    assert app.selectbox(key="email_item").value.startswith("mail-")      # its own email comes first
    next(b for b in app.button if b.label == "Run process").click().run()
    assert not app.exception
    assert any("couldn't be opened as a PDF" in e.value for e in app.error)


def test_an_account_on_its_own_data_starts_on_email_and_sees_no_samples(blank_app):
    db = workspace.db_path(blank_app.session_state["workspace_id"])
    company_data.set_company(db, "Acme Traders Pvt Ltd", ACME_GSTIN)
    assert company_data.import_own_data(db, company_data.VENDORS_TEMPLATE, company_data.POS_TEMPLATE) == []
    open_page(blank_app, "process")
    assert blank_app.segmented_control(key="source").options == ["Email", "Upload a PDF"]
    assert blank_app.segmented_control(key="source").value == "Email"
    assert any("No emails yet" in c.value for c in blank_app.caption)


def test_the_email_source_shows_the_goodinvoice_address_and_how_to_forward_from_the_ap_mailbox(app, monkeypatch):
    monkeypatch.setenv("INBOX_ADDRESS", "ap-inbox@example.com")
    monkeypatch.setenv("INBOX_APP_PASSWORD", "abcdefghijklmnop")
    monkeypatch.setattr(inbox, "check", lambda db, connect=None: None)
    db = workspace.db_path(app.session_state["workspace_id"])
    company_data.set_company(db, "Acme Traders Pvt Ltd", ACME_GSTIN, "ap@acme.example")
    open_page(app, "process")
    choose_source(app, "Email")
    assert [c.value for c in app.code] == [f"ap-inbox+{inbox.code(db)}@example.com"]
    page = " ".join([m.value for m in app.markdown] + [c.value for c in app.caption])
    assert "Your goodinvoice address" in page and "Forward invoices from ap@acme.example" in page
    assert "Forwarding and POP/IMAP" in page                         # the Gmail steps, in the expander


def test_gmails_forwarding_code_is_shown_so_forwarding_can_be_confirmed(app):
    from email.message import EmailMessage

    from engine import mail
    db = workspace.db_path(app.session_state["workspace_id"])
    m = EmailMessage()
    m["From"], m["To"] = "Gmail Team <forwarding-noreply@google.com>", "x@example.com"
    m["Subject"], m["Date"] = "(#123456789) Gmail Forwarding Confirmation", "Tue, 15 Dec 2026 10:40:00 +0530"
    m.set_content("Confirm the request.")
    inbox.keep(db, "3001", mail.parse_email(m.as_bytes()))
    open_page(app, "process")
    choose_source(app, "Email")
    assert any("123456789" in s.value for s in app.success)


def test_settings_keeps_the_ap_email(app):
    open_page(app, "settings")
    app.text_input(key="company_ap_email").input("ap@acme.example")
    app.button(key="company_save").click().run()
    assert not app.exception
    assert company_data.company(workspace.db_path(app.session_state["workspace_id"]))["ap_email"] == "ap@acme.example"
