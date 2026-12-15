"""Emails kept in a workspace: each account's own address, PDFs kept once within the storage limits, the sample
emails of the demo company, and whether each one has been processed."""
import logging
import re
from datetime import date
from email.message import EmailMessage

import pytest

from engine import company_data, inbox, mail, pipeline, store
from engine.config import INVOICES

from test_mailbox import FakeGmail, configured  # noqa: F401  (the fixture)

PDF = b"%PDF-1.4 an invoice"


def message(to: str, subject="Invoice LIT/2026/0300", pdfs=(("invoice.pdf", PDF),)) -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Delivered-To"], m["Subject"] = "Asha <asha@example.com>", to, to, subject
    m["Date"] = "Tue, 15 Dec 2026 10:40:00 +0530"
    m.set_content("Invoice attached for PO-2026-2061.")
    for name, data in pdfs:
        m.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    return m.as_bytes()


def parsed(**kw) -> mail.ParsedEmail:
    return mail.parse_email(message("someone@example.com", **kw))


def test_each_workspace_has_its_own_lasting_code(fresh_db, tmp_path):
    other = tmp_path / "other.db"
    store.reset(other)
    code = inbox.code(fresh_db)
    assert re.fullmatch(r"[0-9a-f]{12}", code)
    assert inbox.code(fresh_db) == code and inbox.code(other) != code


def test_an_email_is_kept_once(fresh_db):
    assert inbox.keep(fresh_db, "1001", parsed()) == 1
    assert inbox.keep(fresh_db, "1001", parsed()) == 0                # checking again adds nothing
    assert inbox.known_ids(fresh_db) == {"1001"}
    mine = [i for i in inbox.items(fresh_db) if not i["sample"]]
    assert [(i["file_name"], i["subject"], i["po_refs"], i["status"]) for i in mine] == [
        ("invoice.pdf", "Invoice LIT/2026/0300", ["PO-2026-2061"], "New")]
    assert inbox.pdf(fresh_db, mine[0]["key"]) == PDF


def test_each_pdf_of_an_email_is_its_own_item_and_an_email_without_one_is_noted(fresh_db):
    inbox.keep(fresh_db, "1001", parsed(pdfs=(("a.pdf", PDF), ("b.pdf", PDF + b"2"))))
    inbox.keep(fresh_db, "1002", parsed(subject="Invoice to follow", pdfs=()))
    mine = [i for i in inbox.items(fresh_db) if not i["sample"]]
    assert sorted(((i["file_name"], i["note"]) for i in mine), key=lambda t: (t[0] or "", t[1] or "")) == [
        (None, "No PDF attached"), ("a.pdf", None), ("b.pdf", None)]


@pytest.mark.parametrize("limit", ["ACCOUNT_LIMIT", "TOTAL_LIMIT"])
def test_past_a_storage_limit_pdfs_are_noted_not_kept(fresh_db, monkeypatch, limit):
    monkeypatch.setattr(inbox, limit, len(PDF) + 5)                   # room for one PDF
    inbox.keep(fresh_db, "1001", parsed(pdfs=(("a.pdf", PDF), ("b.pdf", PDF + b"2"))))
    mine = {i["file_name"]: i for i in inbox.items(fresh_db) if not i["sample"]}
    assert mine["a.pdf"]["note"] is None and inbox.pdf(fresh_db, mine["a.pdf"]["key"]) == PDF
    assert mine["b.pdf"]["note"] == "Not kept: storage limit reached"
    assert inbox.pdf(fresh_db, mine["b.pdf"]["key"]) is None


def test_the_demo_company_shows_its_own_emails_then_four_samples(fresh_db):
    inbox.keep(fresh_db, "1001", parsed())
    items = inbox.items(fresh_db)
    assert [i["sample"] for i in items] == [False, True, True, True, True]
    samples = items[1:]
    assert [s["file_name"] for s in samples] == ["01_litware_clean_po_match.pdf", "06_graphic_design_scanned_no_po.pdf",
                                                 "14_adatum_cover_letter_and_scan.pdf", None]
    assert samples[1]["po_refs"] == ["PO-2026-0022"] and samples[3]["note"] == "No PDF attached"
    assert inbox.pdf(fresh_db, samples[0]["key"]) == (INVOICES / "01_litware_clean_po_match.pdf").read_bytes()


def test_an_account_on_its_own_data_sees_no_sample_emails(fresh_db):
    assert not company_data.import_own_data(fresh_db, company_data.VENDORS_TEMPLATE, company_data.POS_TEMPLATE)
    assert inbox.items(fresh_db) == []


def test_an_email_shows_the_decision_of_its_pdfs_latest_run(fresh_db):
    sample = inbox.items(fresh_db)[0]
    assert sample["status"] == "New"
    pipeline.run(inbox.pdf(fresh_db, sample["key"]), sample["file_name"], db=fresh_db, today=date(2026, 12, 12))
    assert inbox.items(fresh_db)[0]["status"] == "Approved"


def test_checking_mail_keeps_only_emails_addressed_to_this_account(fresh_db, configured):  # noqa: F811
    mine = f"ap-inbox+{inbox.code(fresh_db)}@example.com"
    gmail = FakeGmail({1: ("1001", message(mine)),
                       2: ("1002", message("ap-inbox+000000000000@example.com"))})   # a search quirk
    assert inbox.check(fresh_db, connect=lambda: gmail) is None
    assert inbox.known_ids(fresh_db) == {"1001"}


def test_a_failed_check_says_one_line_and_never_logs_the_password(fresh_db, configured, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    assert inbox.check(fresh_db, connect=lambda: FakeGmail({}, fail_login=True)) == \
        "Couldn't reach the mailbox. Try again in a minute."
    assert "abcdefghijklmnop" not in caplog.text and "abcd efgh" not in caplog.text


def test_without_the_secrets_checking_says_email_is_off(fresh_db):
    assert inbox.check(fresh_db) == "Email intake isn't set up on this server."


def test_a_kept_pdf_can_be_found_by_its_hash_for_the_review_preview(fresh_db):
    from engine.reader import file_sha256
    inbox.keep(fresh_db, "1001", parsed(pdfs=(("a.pdf", PDF),)))
    assert inbox.pdf_by_hash(fresh_db, file_sha256(PDF)) == PDF
    assert inbox.pdf_by_hash(fresh_db, "0" * 64) is None
    assert inbox.pdf_by_hash(fresh_db, None) is None


def test_an_email_that_cannot_be_kept_does_not_stop_the_others(fresh_db, configured, monkeypatch, caplog):  # noqa: F811
    mine = f"ap-inbox+{inbox.code(fresh_db)}@example.com"
    gmail = FakeGmail({1: ("1001", message(mine)), 2: ("1002", message(mine, subject="Invoice LIT/2026/0301"))})
    real_keep = inbox.keep

    def keep(db, message_id, email):
        if message_id == "1002":                     # the newest comes first: make it the one that fails
            raise ValueError("A string literal cannot contain NUL (0x00) characters.")
        return real_keep(db, message_id, email)

    monkeypatch.setattr(inbox, "keep", keep)
    assert inbox.check(fresh_db, connect=lambda: gmail) is None
    assert inbox.known_ids(fresh_db) == {"1001"}
    assert "ValueError" in caplog.text and "NUL" not in caplog.text   # the kind of failure only


def from_google(subject: str, sender="Gmail Team <forwarding-noreply@google.com>") -> mail.ParsedEmail:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "ap-inbox+asha@example.com", subject
    m["Date"] = "Tue, 15 Dec 2026 10:40:00 +0530"
    m.set_content("To allow ap@acme.example to automatically forward mail to your address, confirm the request.")
    return mail.parse_email(m.as_bytes())


def test_gmails_forwarding_confirmation_shows_its_code(fresh_db):
    subject = "(#123456789) Gmail Forwarding Confirmation - Receive Mail from ap@acme.example"
    inbox.keep(fresh_db, "3001", from_google(subject))
    inbox.keep(fresh_db, "3002", from_google(subject, sender="Someone <someone@example.com>"))   # not from Google
    codes = {i["key"]: i["forwarding_code"] for i in inbox.items(fresh_db)}
    mine = [i["key"] for i in inbox.items(fresh_db) if not i["sample"]]
    assert sorted(codes[k] or "" for k in mine) == ["", "123456789"]
    assert all(codes[k] is None for k in codes if k.startswith("sample-"))
