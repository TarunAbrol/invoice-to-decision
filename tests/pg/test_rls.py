"""Row-level security on a real Supabase Postgres: companies never see each other's work; teammates share theirs. Skipped unless
TEST_DATABASE_URL is set (a session-pooler connection string for a test project with the migrations applied)."""
import os

import pytest

from engine import company_data, db, inbox, mail, pg_seed, store, teams

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def two_accounts():
    pytest.importorskip("psycopg")
    db.configure_postgres(DSN)
    pg_seed.ensure_demo_rows()
    with db.connect(db.SHARED) as c:
        ids = [c.execute("INSERT INTO accounts (kind) VALUES ('guest') RETURNING id").fetchone()["id"] for _ in "ab"]
        companies = [teams.start_company(c, i, name="Wide World Importers", uses_own_data=False) for i in ids]
    yield [db.Tenant(i, "Guest", "admin") for i in ids]
    with db.connect(db.SHARED) as c:
        c.execute("DELETE FROM companies WHERE id IN (?, ?)", companies)
        c.execute("DELETE FROM accounts WHERE id IN (?, ?)", ids)
    db.configure_postgres(None)


def test_an_account_cannot_read_another_accounts_runs(two_accounts):
    a, b = two_accounts
    run_id = store.start_run(a, "invoice.pdf", "hash-a")
    assert [r["id"] for r in store.runs(a)] == [run_id]
    assert store.runs(b) == [] and store.run_detail(b, run_id) == (None, [])


def test_an_account_cannot_change_another_accounts_runs(two_accounts):
    a, b = two_accounts
    run_id = store.start_run(a, "invoice.pdf", "hash-a")
    with db.connect(b) as c:
        assert c.execute("UPDATE runs SET decision = 'APPROVE' WHERE id = ?", (run_id,)).rowcount == 0
        assert c.execute("DELETE FROM runs WHERE id = ?", (run_id,)).rowcount == 0
    assert store.run_detail(a, run_id)[0]["decision"] is None


def test_without_an_account_nothing_is_visible(two_accounts):
    with db.connect(db.SHARED) as c:
        c.execute("SET LOCAL ROLE authenticated")
        assert c.execute("SELECT COUNT(*) AS n FROM vendors").fetchone()["n"] == 0
        assert c.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"] == 0


def test_demo_rows_are_visible_only_while_the_account_uses_the_demo_company(two_accounts):
    a, _ = two_accounts
    assert len(store.vendors(a)) == 13 and len(store.ledger(a)) > 0
    with db.connect(db.SHARED) as c:
        c.execute("UPDATE companies SET uses_own_data = true WHERE id = "
                  "(SELECT company_id FROM members WHERE account_id = ?)", (a.account_id,))
    assert store.vendors(a) == [] and store.ledger(a) == []


def test_an_account_cannot_change_the_demo_company(two_accounts):
    a, _ = two_accounts
    with db.connect(a) as c:
        assert c.execute("UPDATE vendors SET bank_account = '1' WHERE tenant_id IS NULL").rowcount == 0
    with pytest.raises(Exception, match="row-level security"):
        with db.connect(a) as c:
            c.execute("INSERT INTO vendors (tenant_id, vendor_id) VALUES (NULL, 'V999')")


def test_reset_clears_only_this_accounts_work(two_accounts):
    a, b = two_accounts
    store.start_run(a, "a.pdf", "hash-a")
    kept = store.start_run(b, "b.pdf", "hash-b")
    store.reset(a)
    assert store.runs(a) == [] and [r["id"] for r in store.runs(b)] == [kept]
    assert len(store.vendors(a)) == 13                                  # the demo company is untouched


def test_an_account_changes_only_its_own_company_profile(two_accounts):
    a, b = two_accounts
    company_data.set_company(a, "Acme Traders Inc.")
    assert company_data.company(a)["name"] == "Acme Traders Inc."
    assert company_data.company(b)["name"] == "Wide World Importers"
    with db.connect(db.SHARED) as c:
        company_a = c.execute("SELECT company_id FROM members WHERE account_id = ?", (a.account_id,)).fetchone()
    with db.connect(b) as c:
        assert c.execute("UPDATE companies SET name = 'x' WHERE id = ?", (company_a["company_id"],)).rowcount == 0
        assert c.execute("SELECT COUNT(*) AS n FROM companies").fetchone()["n"] == 1    # only its own company


def test_teammates_share_their_companys_work(two_accounts):
    a, b = two_accounts
    run_id = store.start_run(a, "invoice.pdf", "hash-a")
    with db.connect(db.SHARED) as c:
        company = c.execute("SELECT company_id FROM members WHERE account_id = ?", (a.account_id,)).fetchone()
        c.execute("UPDATE members SET company_id = ?, role = 'clerk' WHERE account_id = ?",
                  (company["company_id"], b.account_id))
    clerk = db.Tenant(b.account_id, "Ben", "clerk")
    assert [(r["id"], r["actor_name"]) for r in store.runs(clerk)] == [(run_id, "Guest")]


def test_an_account_cannot_change_how_it_signs_in(two_accounts):
    import psycopg

    a, _ = two_accounts
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.connect(a) as c:
            c.execute("UPDATE accounts SET kind = 'password' WHERE id = ?", (a.account_id,))


def test_an_import_stays_in_its_account(two_accounts):
    a, b = two_accounts
    assert company_data.import_own_data(a, company_data.VENDORS_TEMPLATE, company_data.POS_TEMPLATE) == []
    assert company_data.company(a)["uses_own_data"] and not company_data.company(b)["uses_own_data"]
    assert len(store.vendors(b)) == 13 and len(store.vendors(a)) == 2
    company_data.use_demo_data(a)
    assert len(store.vendors(a)) == 13


def _emailed_invoice() -> mail.ParsedEmail:
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Asha <asha@example.com>", "ap-inbox@example.com", "Invoice LIT-2026-0300"
    m.set_content("Invoice attached.")
    m.add_attachment(b"%PDF-1.4 an invoice", maintype="application", subtype="pdf", filename="invoice.pdf")
    return mail.parse_email(m.as_bytes())


def test_an_account_never_sees_or_changes_another_accounts_emails(two_accounts):
    import psycopg

    a, b = two_accounts
    inbox.keep(a, "1001", _emailed_invoice())
    [kept] = [i for i in inbox.items(a) if not i["sample"]]
    assert [i for i in inbox.items(b) if not i["sample"]] == [] and inbox.known_ids(b) == set()
    assert inbox.pdf(b, kept["key"]) is None and inbox.pdf_by_hash(b, kept["file_hash"]) is None
    with pytest.raises(psycopg.errors.InsufficientPrivilege):            # kept emails are never edited
        with db.connect(b) as c:
            c.execute("UPDATE inbox SET sender = 'x'")
    with db.connect(b) as c:
        assert c.execute("DELETE FROM inbox WHERE message_id = '1001'").rowcount == 0
    assert inbox.known_ids(a) == {"1001"}


def test_removing_a_guest_removes_its_emails(two_accounts):
    a, _ = two_accounts
    inbox.keep(a, "1001", _emailed_invoice())
    with db.connect(db.SHARED) as c:                                   # what the idle-guest clean-up does
        company = c.execute("SELECT company_id FROM members WHERE account_id = ?", (a.account_id,)).fetchone()
        c.execute("DELETE FROM companies WHERE id = ?", (company["company_id"],))
        c.execute("DELETE FROM accounts WHERE id = ?", (a.account_id,))
        assert c.execute("SELECT COUNT(*) AS n FROM inbox WHERE tenant_id = ?",
                         (company["company_id"],)).fetchone()["n"] == 0
