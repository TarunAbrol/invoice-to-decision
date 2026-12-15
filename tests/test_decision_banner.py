"""The decision banner says when an invoice came by email, and when its PO was taken from the email."""
from ui.components import decision_banner


def _result(**extra) -> dict:
    r = {"decision": "APPROVE", "headline": "Approve.", "fields": {"invoice_number": "GRD-2026-0087", "total": 100.0},
         "vendor_name": "Graphic Design Institute", "po_matched": "PO-2026-0022", "po_info": {"method": "explicit"},
         "duration_ms": 1200, "confidence_level": "High", "confidence": 0.9, "run_id": 7}
    r.update(extra)
    return r


def test_banner_names_the_sender_of_an_emailed_invoice():
    html = decision_banner(_result(email={"sender": "Accounts <accounts@graphicdesign.example>",
                                          "subject": "Invoice", "received_at": "2026-12-14T09:00:00+00:00"}))
    assert "From email · Accounts &lt;accounts@graphicdesign.example&gt;" in html


def test_banner_has_no_email_chip_for_an_upload():
    assert "From email" not in decision_banner(_result())


def test_banner_marks_a_po_taken_from_the_email():
    html = decision_banner(_result(po_info={"method": "email"}))
    assert "PO-2026-0022 (from the email)" in html
