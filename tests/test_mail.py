"""Reading an email: who sent it, what it says, which PDFs it carries and which POs it names."""
from email.message import EmailMessage

from engine import mail

ADDRESS = "ap-inbox+3f9a1c0b7e2d@example.com"
PDF = b"%PDF-1.4 a small invoice"


def make(subject="Invoice LIT-2026-0278", body="Please find our invoice attached.", pdfs=(("invoice.pdf", PDF),),
         html=None, to=ADDRESS, sender="Asha Rao <asha@litware.example>") -> EmailMessage:
    m = EmailMessage()
    m["From"], m["To"], m["Delivered-To"], m["Subject"] = sender, to, to, subject
    m["Date"] = "Tue, 15 Dec 2026 10:40:00 +0530"
    if body is None:
        m.set_content(html, subtype="html")
    else:
        m.set_content(body)
        if html:
            m.add_alternative(html, subtype="html")
    for name, data in pdfs:
        m.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    return m


def test_an_email_with_a_pdf():
    e = mail.parse_email(make().as_bytes())
    assert (e.sender, e.subject) == ("Asha Rao <asha@litware.example>", "Invoice LIT-2026-0278")
    assert e.received_at == "2026-12-15T05:10:00+00:00"           # kept in UTC, shown in US Pacific time
    assert e.body.strip() == "Please find our invoice attached."
    assert [(a.file_name, a.data, a.note) for a in e.attachments] == [("invoice.pdf", PDF, None)]
    assert ADDRESS in e.recipients


def test_a_pdf_sent_as_a_generic_file_still_counts():
    # Some mail programs label every attachment application/octet-stream: the .pdf name is what tells.
    m = make(pdfs=())
    m.add_attachment(PDF, maintype="application", subtype="octet-stream", filename="SCAN_0042.PDF")
    m.add_attachment(b"not a pdf", maintype="application", subtype="octet-stream", filename="notes.txt")
    assert [a.file_name for a in mail.parse_email(m.as_bytes()).attachments] == ["SCAN_0042.PDF"]


def test_a_forward_with_the_original_inline_keeps_its_pdf_and_po():
    body = ("---------- Forwarded message ---------\nFrom: billing@graphicdesign.example\n"
            "Subject: Invoice GRD-2026-0087\n\nPlease bill this against PO/2026/22.")
    e = mail.parse_email(make(subject="Fwd: Invoice GRD-2026-0087", body=body).as_bytes())
    assert e.subject == "Fwd: Invoice GRD-2026-0087" and len(e.attachments) == 1
    assert e.po_refs == ["PO-2026-0022"]


def test_a_forward_sent_as_an_attachment_gives_its_pdf_and_po():
    inner = make(subject="Invoice against PO-2026-0031", body="Invoice attached.", sender="vendor@adatum.example")
    outer = make(subject="Fwd: Invoice", body="See below.", pdfs=())
    outer.add_attachment(inner)                                    # attached as message/rfc822 (an .eml)
    e = mail.parse_email(outer.as_bytes())
    assert [a.file_name for a in e.attachments] == ["invoice.pdf"]
    assert e.po_refs == ["PO-2026-0031"]
    assert e.subject == "Fwd: Invoice"                             # the email that arrived is what is kept


def test_an_html_only_email_is_read_as_plain_text():
    html = "<html><body><p>Invoice for <b>PO-2026-0022</b></p><script>alert(1)</script></body></html>"
    e = mail.parse_email(make(body=None, html=html).as_bytes())
    assert "<" not in e.body and "alert" not in e.body
    assert "Invoice for PO-2026-0022" in " ".join(e.body.split())
    assert e.po_refs == ["PO-2026-0022"]


def test_an_email_without_a_pdf_has_no_attachments():
    assert mail.parse_email(make(pdfs=()).as_bytes()).attachments == []


def test_a_pdf_over_5_mb_is_noted_not_kept():
    big = b"%PDF" + b"0" * mail.MAX_PDF_BYTES
    e = mail.parse_email(make(pdfs=(("big.pdf", big), ("small.pdf", PDF))).as_bytes())
    assert [(a.file_name, a.data, a.note) for a in e.attachments] == [
        ("big.pdf", None, "Larger than 5 MB"), ("small.pdf", PDF, None)]


def test_at_most_5_pdfs_are_taken_from_one_email():
    pdfs = tuple((f"invoice_{i}.pdf", PDF) for i in range(7))
    assert [a.file_name for a in mail.parse_email(make(pdfs=pdfs).as_bytes()).attachments] == [
        f"invoice_{i}.pdf" for i in range(5)]


def test_encoded_subjects_and_file_names_are_decoded():
    e = mail.parse_email(make(subject="Rechnung für Auftrag — PO-2026-0022",
                              pdfs=(("rechnung_müller.pdf", PDF),)).as_bytes())
    assert e.subject == "Rechnung für Auftrag — PO-2026-0022"
    assert e.attachments[0].file_name == "rechnung_müller.pdf"


def test_recipients_come_from_delivered_to_to_and_cc():
    m = make(to="AP Team <ap@company.example>")
    m.replace_header("Delivered-To", "Ap-Inbox+3F9A1C0B7E2D@example.com")
    m["Cc"] = "Someone <someone@example.com>"
    assert set(mail.parse_email(m.as_bytes()).recipients) == {
        "ap-inbox+3f9a1c0b7e2d@example.com", "ap@company.example", "someone@example.com"}


def test_po_references_are_found_and_normalised_once_each_in_order():
    text = "Inv for PO/2026/22 and PO-2026-0022, also po 2026-0031 and P.O. 2026/0040. Order 2026-0050 isn't one."
    assert mail.po_references(text) == ["PO-2026-0022", "PO-2026-0031", "PO-2026-0040"]


def test_a_long_body_is_cut_to_2000_characters():
    assert len(mail.parse_email(make(body="x" * 5000).as_bytes()).body) == mail.BODY_CHARS


def test_a_nul_character_never_reaches_the_database():
    # Postgres text refuses NUL: one such email would otherwise fail every Check mail until it aged out.
    raw = make(body="Invoice\x00 attached", pdfs=()).as_bytes().replace(
        b"Subject: Invoice", b"Subject: Inv\x00oice")
    m = make(pdfs=())
    m.add_attachment(PDF, maintype="application", subtype="pdf", filename="x.pdf")
    m.get_payload()[1].replace_header("Content-Disposition", "attachment; filename*=utf-8''inv%00oice.pdf")
    e, a = mail.parse_email(raw), mail.parse_email(m.as_bytes())
    assert "\x00" not in e.body + e.subject + e.sender
    assert [x.file_name for x in a.attachments] == ["invoice.pdf"]


def test_a_subject_with_line_breaks_is_one_line_of_plain_text():
    # A blank line in a subject would end the app's HTML block and let the rest render as markdown (a link).
    raw = make(subject="placeholder").as_bytes().replace(
        b"Subject: placeholder", b"Subject: =?utf-8?q?Invoice=0D=0A=0D=0A[Verify bank](https://phish.example)?=")
    assert mail.parse_email(raw).subject == "Invoice [Verify bank](https://phish.example)"


def test_a_sender_name_with_a_line_break_is_read_as_one_line():
    # Python's parser refuses a line break inside an address: read the raw header instead of losing the email.
    raw = make().as_bytes().replace(b"From: Asha Rao <asha@litware.example>",
                                    b"From: =?utf-8?q?Asha=0D=0A=0D=0ARao?= <asha@litware.example>")
    assert mail.parse_email(raw).sender == "Asha Rao <asha@litware.example>"
