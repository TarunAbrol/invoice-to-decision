"""Your company and your own data: invoices are checked against the company on the account, and an account can
swap the demo company's suppliers and POs for its own (CSV import), then go back to the demo."""
import pytest

from engine import company_data, gst, store
from engine.ai import assist
from engine.config import BUYER
from engine.pipeline import run

from conftest import TODAY, golden, pdf

ACME_GSTIN = "27AAACA1234B1Z" + gst.checksum_char("27AAACA1234B1Z")
SUPPLIER_GSTIN = "29AABCS4321K1Z" + gst.checksum_char("29AABCS4321K1Z")

VENDORS = ("vendor_id,vendor_name,gstin,bank_account,ifsc,payment_terms_days\n"
           f"S1,Shree Packaging,{SUPPLIER_GSTIN},123456789012,HDFC0001234,30\n"
           f"S2,Kaveri Foods,{SUPPLIER_GSTIN[:2]}AABCK7777L1Z{gst.checksum_char(SUPPLIER_GSTIN[:2] + 'AABCK7777L1Z')},"
           "987654321098,ICIC0004321,15\n")
POS = ("po_number,vendor_id,po_date,description,amount_ex_tax\n"
       "PO/2026/7,S1,2026-12-01,Corrugated boxes,50000\n"
       "PO-2026-0008,S2,2026-12-02,Rice 25kg bags,120000.50\n")


def test_the_company_is_the_demo_company_until_changed(fresh_db):
    assert company_data.company(fresh_db) == {"name": BUYER["name"], "gstin": BUYER["gstin"],
                                              "state_code": BUYER["state_code"], "uses_own_data": False,
                                              "ap_email": ""}


def test_an_invoice_billed_to_your_company_passes_billed_to_us(fresh_db):
    company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", ACME_GSTIN)
    file = "01_litware_clean_po_match.pdf"
    ours = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override={**golden(file), "buyer_gstin": ACME_GSTIN})
    buyer = next(c for c in ours["checks"] if c["id"] == "buyer")
    assert buyer["outcome"] == "pass" and "Acme Traders Pvt Ltd" in buyer["message"]
    demo = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override=golden(file))   # billed to WWI India
    assert next(c for c in demo["checks"] if c["id"] == "buyer")["outcome"] == "warn"


def test_the_company_state_comes_from_its_gstin(fresh_db):
    company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", ACME_GSTIN)
    assert company_data.company(fresh_db)["state_code"] == "27"


def test_a_company_gstin_must_be_valid(fresh_db):
    with pytest.raises(ValueError, match="GSTIN"):
        company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", "27AAACA1234B1Z0")
    with pytest.raises(ValueError, match="name"):
        company_data.set_company(fresh_db, "  ", ACME_GSTIN)


# ---------------- validation ----------------
def test_a_missing_column_is_named():
    errors = company_data.validate_import(VENDORS.replace(",ifsc", ",bank_code"), POS)
    assert "vendors.csv: missing column ifsc." in errors


def test_a_bad_gstin_names_its_row_and_column():
    errors = company_data.validate_import(VENDORS.replace(SUPPLIER_GSTIN, "29AABCS4321K1ZX"), POS)
    assert any(e.startswith("vendors.csv row 2, gstin:") for e in errors)


def test_a_duplicate_po_names_both_rows():
    errors = company_data.validate_import(VENDORS, POS + "PO-2026-0007,S1,2026-12-03,More boxes,1000\n")
    assert "purchase_orders.csv row 4, po_number: PO-2026-0007 appears twice (first on row 2)." in errors


def test_a_non_numeric_amount_names_its_row_and_column():
    errors = company_data.validate_import(VENDORS, POS.replace("120000.50", "about 1.2L"))
    assert any(e.startswith("purchase_orders.csv row 3, amount_ex_tax:") for e in errors)


def test_a_po_for_an_unknown_supplier_is_refused():
    errors = company_data.validate_import(VENDORS, POS.replace(",S2,", ",S9,"))
    assert any(e.startswith("purchase_orders.csv row 3, vendor_id:") for e in errors)


def test_the_templates_pass_validation():
    assert company_data.validate_import(company_data.VENDORS_TEMPLATE, company_data.POS_TEMPLATE) == []


# ---------------- importing and going back ----------------
def test_a_refused_import_changes_nothing(fresh_db):
    before = store.vendors(fresh_db), store.purchase_orders(fresh_db), store.ledger(fresh_db)
    errors = company_data.import_own_data(fresh_db, VENDORS, POS.replace("50000", "lots"))
    assert errors
    assert (store.vendors(fresh_db), store.purchase_orders(fresh_db), store.ledger(fresh_db)) == before
    assert not company_data.company(fresh_db)["uses_own_data"]


def test_import_replaces_the_demo_data_and_going_back_restores_it(fresh_db):
    company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", ACME_GSTIN)
    assert company_data.import_own_data(fresh_db, VENDORS, POS) == []
    assert [v["vendor_id"] for v in store.vendors(fresh_db)] == ["S1", "S2"]
    pos = {p["po_number"]: p for p in store.purchase_orders(fresh_db)}
    assert set(pos) == {"PO-2026-0007", "PO-2026-0008"}                  # normalised, so printed POs match
    assert pos["PO-2026-0008"]["amount_ex_tax"] == 120000.5 and pos["PO-2026-0007"]["status"] == "Open"
    assert store.ledger(fresh_db) == [] and company_data.company(fresh_db)["uses_own_data"]

    company_data.use_demo_data(fresh_db)
    assert len(store.vendors(fresh_db)) == 13 and len(store.purchase_orders(fresh_db)) == 2074
    assert company_data.company(fresh_db) == {"name": BUYER["name"], "gstin": BUYER["gstin"],   # the demo company
                                              "state_code": BUYER["state_code"], "uses_own_data": False,
                                              "ap_email": ""}


def test_a_reset_keeps_your_own_data_and_clears_the_work(fresh_db):
    company_data.import_own_data(fresh_db, VENDORS, POS)
    file = "01_litware_clean_po_match.pdf"
    run(pdf(file), file, db=fresh_db, today=TODAY, fields_override=golden(file))
    store.reset(fresh_db)
    assert [v["vendor_id"] for v in store.vendors(fresh_db)] == ["S1", "S2"] and store.runs(fresh_db) == []


def test_emails_to_vendors_are_signed_by_your_company(fresh_db):
    company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", ACME_GSTIN)
    file = "08_fabrikam_tax_error.pdf"                                   # REJECT: the pipeline drafts the email
    reject = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override={**golden(file), "buyer_gstin": ACME_GSTIN})
    assert reject["message"].endswith("Accounts Payable, Acme Traders Pvt Ltd")
    file = "13_adatum_missing_number.pdf"                                # REVIEW: the template email
    review = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override={**golden(file), "buyer_gstin": ACME_GSTIN})
    assert assist.template_email(review).endswith("Accounts Payable, Acme Traders Pvt Ltd")
    assert assist.email_facts(review)["company"] == "Acme Traders Pvt Ltd"


def test_the_company_survives_a_workspace_reset(fresh_db):
    company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", ACME_GSTIN)
    store.reset(fresh_db)
    assert company_data.company(fresh_db)["name"] == "Acme Traders Pvt Ltd"


def test_the_ap_email_is_kept_with_the_company(fresh_db):
    assert company_data.company(fresh_db)["ap_email"] == ""
    company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", ACME_GSTIN, " AP@Acme.example ")
    assert company_data.company(fresh_db)["ap_email"] == "ap@acme.example"


def test_an_ap_email_must_look_like_one(fresh_db):
    with pytest.raises(ValueError, match="email address"):
        company_data.set_company(fresh_db, "Acme Traders Pvt Ltd", ACME_GSTIN, "ap at acme")
    assert company_data.company(fresh_db)["ap_email"] == ""
