"""PO inference when no PO is printed (SPEC section 9, item 3)."""
from engine import rules, store
from engine.config import Policy

from conftest import golden


def test_sample_06_scores_both_open_pos(fresh_db):
    fields = golden("06_graphic_design_scanned_no_po.pdf")
    vendor = next(v for v in store.vendors(fresh_db) if v["vendor_id"] == "V005")
    po, checks, info = rules.match_po(fields, vendor, store.purchase_orders(fresh_db), Policy())
    scores = {c["po"]: round(c["score"], 2) for c in info["candidates"]}
    assert scores == {"PO-2026-0022": 1.00, "PO-2026-0013": 0.54}
    assert po["po_number"] == "PO-2026-0022"


# ---------- a PO named in the email the invoice came with (SPEC section 15.5) ----------
from datetime import date  # noqa: E402

from engine import pipeline  # noqa: E402
from conftest import pdf  # noqa: E402

SCAN_NO_PO = "06_graphic_design_scanned_no_po.pdf"


def _match(db, file, vendor_id, email_pos):
    vendor = next(v for v in store.vendors(db) if v["vendor_id"] == vendor_id)
    return rules.match_po(golden(file), vendor, store.purchase_orders(db), Policy(), email_pos=email_pos)


def test_with_no_po_printed_the_po_named_in_the_email_is_used(fresh_db):
    # The email says which PO; inference would have picked PO-2026-0022, the email's PO-2026-0013 wins.
    po, checks, info = _match(fresh_db, SCAN_NO_PO, "V005", ["PO-2026-0013"])
    assert po["po_number"] == "PO-2026-0013"
    assert (info["method"], info["from_email"]) == ("email", "PO-2026-0013")
    assert "The email names PO-2026-0013" in checks[0]["message"]
    assert any(c["id"] == "amount" for c in checks)                # the usual balance check still runs


def test_a_po_printed_on_the_invoice_beats_a_different_one_in_the_email(fresh_db):
    po, checks, info = _match(fresh_db, "01_litware_clean_po_match.pdf", "V007", ["PO-2026-2026"])
    assert (po["po_number"], info["method"]) == ("PO-2026-2061", "explicit")
    note = next(c for c in checks if c["id"] == "po_email")
    assert (note["outcome"], note["action"]) == ("warn", None)
    assert "The email names PO-2026-2026 but the invoice prints PO-2026-2061" in note["message"]


def test_the_same_po_in_the_email_and_on_the_invoice_adds_nothing(fresh_db):
    _, checks, _ = _match(fresh_db, "01_litware_clean_po_match.pdf", "V007", ["PO-2026-2061"])
    assert not any(c["id"] == "po_email" for c in checks)


def test_another_vendors_po_in_the_email_is_not_used(fresh_db):
    po, checks, info = _match(fresh_db, SCAN_NO_PO, "V005", ["PO-2026-2061", "PO-2026-9999"])
    assert (po["po_number"], info["method"]) == ("PO-2026-0022", "inferred")
    note = next(c for c in checks if c["id"] == "po_email")
    assert note["outcome"] == "info" and note["action"] is None
    assert "PO-2026-2061" in note["message"] and "none is this vendor's" in note["message"]


def test_two_of_this_vendors_pos_in_the_email_fall_back_to_inference(fresh_db):
    po, checks, info = _match(fresh_db, SCAN_NO_PO, "V005", ["PO-2026-0022", "PO-2026-0013"])
    assert info["method"] == "inferred"
    assert "more than one" in next(c for c in checks if c["id"] == "po_email")["message"]


EMAIL_06 = {"sender": "Billing <billing@graphicdesign.example>", "subject": "Invoice GRD-2026-0087 against PO-2026-0022",
            "received_at": "2026-12-11T04:30:00+00:00", "po_refs": ["PO-2026-0022"]}


def test_an_invoice_from_email_says_so_and_takes_its_po_from_the_email(fresh_db):
    r = pipeline.run(pdf(SCAN_NO_PO), SCAN_NO_PO, db=fresh_db, today=date(2026, 12, 12), email=EMAIL_06,
                     fields_override=golden(SCAN_NO_PO))
    assert r["decision"] == "APPROVE"
    assert r["po_info"]["method"] == "email" and r["confidence"] == 0.81   # read from a scan x PO not printed
    assert r["stages"][0]["summary"].startswith(
        'From email: Billing <billing@graphicdesign.example>, "Invoice GRD-2026-0087 against PO-2026-0022".')
    assert r["email"] == {k: EMAIL_06[k] for k in ("sender", "subject", "received_at")}
    assert "taken from the email" in r["headline"]


def test_without_an_email_nothing_changes(fresh_db):
    r = pipeline.run(pdf(SCAN_NO_PO), SCAN_NO_PO, db=fresh_db, today=date(2026, 12, 12),
                     fields_override=golden(SCAN_NO_PO))
    assert r["po_info"]["method"] == "inferred" and "email" not in r
    assert not r["stages"][0]["summary"].startswith("From email")
