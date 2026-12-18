"""Many invoices at once: every new email, or several uploaded PDFs, run in one click; each email says up front
whether it was processed; and the result shown is always the selected invoice's own, never just the last run."""
from datetime import date
from email.message import EmailMessage

from engine import inbox, mail, pipeline, store, workspace
from engine.reader import file_sha256

from conftest import pdf
from test_pages import app, choose_source, open_page  # noqa: F401  (app is a fixture)

FAB, TAX_ERROR, INCLUSIVE = "02_fabrikam_multiline_services.pdf", "08_fabrikam_tax_error.pdf", "09_adatum_tax_inclusive.pdf"


def keep(db, message_id: str, file: str | None, day: int) -> None:
    """An email that reached this workspace's address, carrying one sample PDF (or none)."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Fabrikam AR <ar@fabrikam.example>", "ap-inbox+wwi@example.com", f"Invoice {file}"
    m["Date"] = f"{day} Dec 2026 10:00:00 +0000"
    m.set_content("Invoice attached.")
    if file:
        m.add_attachment(pdf(file), maintype="application", subtype="pdf", filename=file)
    inbox.keep(db, message_id, mail.parse_email(m.as_bytes()))


def own(db) -> dict:
    """This workspace's received emails (not the samples), by file name."""
    return {i["file_name"]: i for i in inbox.items(db) if not i["sample"]}


def page(app) -> str:
    return " ".join(m.value for m in app.markdown)


def button(app, label):
    return next((b for b in app.button if b.label == label), None)


def db_of(app):
    return workspace.db_path(app.session_state["workspace_id"])


# ---------------- engine ----------------
def test_the_latest_result_of_a_file_is_found_by_its_hash(fresh_db):
    r = pipeline.run(pdf(FAB), FAB, db=fresh_db, today=date(2026, 12, 12))
    found = store.latest_result(fresh_db, file_sha256(pdf(FAB)))
    assert (found["run_id"], found["decision"]) == (r["run_id"], "APPROVE")
    assert store.latest_result(fresh_db, file_sha256(pdf(INCLUSIVE))) is None


def test_unprocessed_emails_are_the_new_ones_with_a_pdf_each_file_once(fresh_db):
    keep(fresh_db, "1", FAB, 15)
    keep(fresh_db, "2", INCLUSIVE, 16)
    keep(fresh_db, "3", None, 17)                     # no PDF: nothing to run
    keep(fresh_db, "4", FAB, 18)                      # the same PDF again: run once
    assert sorted(i["file_name"] for i in inbox.unprocessed(fresh_db)) == [FAB, INCLUSIVE]
    pipeline.run(pdf(FAB), FAB, db=fresh_db, today=date(2026, 12, 12))
    assert [i["file_name"] for i in inbox.unprocessed(fresh_db)] == [INCLUSIVE]     # samples are never included


# ---------------- the Process invoice page ----------------
def test_the_result_shown_is_the_selected_emails_own_not_the_last_run(app):
    db = db_of(app)
    keep(db, "1", FAB, 15)
    keep(db, "2", INCLUSIVE, 16)
    open_page(app, "process")
    choose_source(app, "Email")
    app.selectbox(key="email_item").set_value(own(db)[FAB]["key"]).run()
    button(app, "Run process").click().run()
    headline = app.session_state["last"]["headline"]
    assert headline in page(app)
    app.selectbox(key="email_item").set_value(own(db)[INCLUSIVE]["key"]).run()     # a new one: nothing run yet
    assert not app.exception
    assert headline not in page(app)
    assert '<span class="itd-step-no">3</span>Decision</div>' not in page(app)      # no Decision card at all
    app.selectbox(key="email_item").set_value(own(db)[FAB]["key"]).run()           # back: its own result again
    assert headline in page(app)


def test_each_email_line_starts_with_its_status(app):
    db = db_of(app)
    keep(db, "1", FAB, 15)
    keep(db, "2", INCLUSIVE, 16)
    pipeline.run(pdf(FAB), FAB, db=db)
    open_page(app, "process")
    choose_source(app, "Email")
    labels = app.selectbox(key="email_item").options
    assert labels[0].startswith("New · ") and INCLUSIVE in labels[0]         # newest first
    assert labels[1].startswith("Approved · ") and FAB in labels[1]
    assert all(label.split(" · ")[1] == "Sample" for label in labels[2:])   # the samples come last, marked
    assert any(c.value == "1 new · 1 processed" for c in app.caption)


def test_run_all_new_processes_every_new_email_in_one_click(app):
    db = db_of(app)
    app.session_state["pace"] = 0
    keep(db, "1", FAB, 15)
    keep(db, "2", TAX_ERROR, 16)
    keep(db, "3", INCLUSIVE, 17)
    keep(db, "4", None, 18)
    open_page(app, "process")
    choose_source(app, "Email")
    button(app, "Run all new (3)").click().run()
    assert not app.exception and not app.error
    assert {f: own(db)[f]["status"] for f in (FAB, TAX_ERROR, INCLUSIVE)} == {
        FAB: "Approved", TAX_ERROR: "Rejected", INCLUSIVE: "Approved"}
    sample_files = {i["file_hash"] for i in inbox.items(db) if i["sample"] and i["file_hash"]}
    assert not sample_files & set(store.decisions_by_hash(db))             # the sample emails were left alone
    summary = page(app)
    assert "Batch results" in summary and all(f in summary for f in (FAB, TAX_ERROR, INCLUSIVE))
    assert "3 run: 2 approved, 1 rejected" in summary
    assert button(app, "Run all new (3)") is None                          # nothing new is left
    assert not any(label.startswith("New") for label in app.selectbox(key="email_item").options[:4])


def test_several_uploaded_pdfs_run_in_one_go(app):
    db = db_of(app)
    app.session_state["pace"] = 0
    open_page(app, "process")
    choose_source(app, "Upload a PDF")
    app.file_uploader(key="upload").set_value([(FAB, pdf(FAB), "application/pdf"),
                                                (INCLUSIVE, pdf(INCLUSIVE), "application/pdf")]).run()
    assert not app.exception
    button(app, "Run all new (2)").click().run()
    assert not app.exception and not app.error
    decisions = store.decisions_by_hash(db)
    assert [decisions.get(file_sha256(pdf(f))) for f in (FAB, INCLUSIVE)] == ["APPROVE", "APPROVE"]
    for i, f in enumerate((FAB, INCLUSIVE)):                                # each file shows its own result
        app.selectbox(key="upload_item").set_value(i).run()
        assert store.latest_result(db, file_sha256(pdf(f)))["headline"] in page(app)


def test_a_file_that_cannot_be_read_does_not_stop_the_batch(app):
    db = db_of(app)
    app.session_state["pace"] = 0
    open_page(app, "process")
    choose_source(app, "Upload a PDF")
    app.file_uploader(key="upload").set_value([("broken.pdf", b"this is not a pdf", "application/pdf"),
                                                (INCLUSIVE, pdf(INCLUSIVE), "application/pdf")]).run()
    button(app, "Run all new (2)").click().run()
    assert not app.exception
    assert store.decisions_by_hash(db).get(file_sha256(pdf(INCLUSIVE))) == "APPROVE"
    summary = page(app)
    assert "broken.pdf" in summary and "couldn't be opened as a PDF" in summary
