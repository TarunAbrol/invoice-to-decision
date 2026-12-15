"""Your company and your own data: invoices are checked against the company on the account, and an account can
swap the demo company's suppliers and POs for its own (CSV import), then go back to the demo."""
import re
from datetime import datetime, timezone

import pytest

from engine import company_data, inbox, shared, store
from engine.ai import assist
from engine.config import BUYER
from engine.pipeline import run

from conftest import TODAY, golden, pdf

ACME = "Acme Traders Inc."
SUPPLIER_EIN = "94-3187265"

VENDORS = ("vendor_id,vendor_name,tax_id,bank_account,routing_number,payment_terms_days\n"
           f"S1,Bayside Packaging LLC,{SUPPLIER_EIN},40012345678,121000358,30\n"
           "S2,Prairie Foods Inc,,6012345678901,071000013,15\n")
POS = ("po_number,vendor_id,po_date,description,amount_ex_tax\n"
       "PO/2026/7,S1,2026-12-01,Corrugated boxes,5000\n"
       "PO-2026-0008,S2,2026-12-02,Rice 25 lb bags,1200.50\n")


def test_the_company_is_the_demo_company_until_changed(fresh_db):
    assert company_data.company(fresh_db) == {"name": BUYER["name"], "uses_own_data": False, "ap_email": "",
                                              "updated_by": "", "updated_at": ""}


def test_settings_changes_record_who(fresh_db):
    company_data.set_company(fresh_db, ACME, "ap@acme.example")
    after = company_data.company(fresh_db)
    assert after["updated_by"] == "You"                                 # a local workspace is one person
    assert datetime.fromisoformat(after["updated_at"]).date() == datetime.now(timezone.utc).date()


def test_the_mailbox_code_is_named_after_the_company_once(fresh_db):
    assert re.fullmatch(r"[0-9a-f]{12}", inbox.code(fresh_db))          # random until the company has a name
    company_data.set_company(fresh_db, ACME)
    assert inbox.code(fresh_db) == "acme-traders"
    company_data.set_company(fresh_db, "Bayside Holdings LLC")
    assert inbox.code(fresh_db) == "acme-traders"                       # vendors may already use it: it stays


def test_two_companies_with_the_same_name_get_different_codes():
    with shared.connect() as c:
        first, second = (c.execute("INSERT INTO companies (name) VALUES ('') RETURNING id").fetchone()["id"]
                         for _ in "ab")
        company_data.name_mailbox(c, "companies", first, ACME)
        company_data.name_mailbox(c, "companies", second, "ACME Traders, LLC")
        codes = [c.execute("SELECT inbox_code FROM companies WHERE id = ?", (i,)).fetchone()["inbox_code"]
                 for i in (first, second)]
    assert codes == ["acme-traders", "acme-traders-2"]


def test_a_mailbox_code_has_only_safe_characters():
    assert company_data.mailbox_code('Bob "&" Sons, Inc.') == "bob-sons"    # nothing that could change a Gmail search
    assert company_data.mailbox_code("Café Lumière Co.") == "cafe-lumiere"
    assert company_data.mailbox_code("Company") == "company"                # a suffix alone is still a name
    assert company_data.mailbox_code("!!!") == ""                           # nothing left: the random code stays
    assert len(company_data.mailbox_code("x" * 80)) <= 30


def test_an_invoice_billed_to_your_company_passes_billed_to_us(fresh_db):
    company_data.set_company(fresh_db, ACME)
    file = "01_litware_clean_po_match.pdf"
    ours = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override={**golden(file), "bill_to": "ACME TRADERS, INC"})
    buyer = next(c for c in ours["checks"] if c["id"] == "buyer")
    assert buyer["outcome"] == "pass" and ACME in buyer["message"]
    demo = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override=golden(file))   # billed to Wide World Importers
    assert next(c for c in demo["checks"] if c["id"] == "buyer")["outcome"] == "warn"


def test_a_company_needs_a_name(fresh_db):
    with pytest.raises(ValueError, match="name"):
        company_data.set_company(fresh_db, "  ")


# ---------------- validation ----------------
def test_a_missing_column_is_named():
    errors = company_data.validate_import(VENDORS.replace(",routing_number", ",bank_code"), POS)
    assert "vendors.csv: missing column routing_number." in errors


def test_a_bad_ein_names_its_row_and_column():
    errors = company_data.validate_import(VENDORS.replace(SUPPLIER_EIN, "00-3187265"), POS)   # 00 is not an IRS prefix
    assert any(e.startswith("vendors.csv row 2, tax_id:") for e in errors)


def test_a_supplier_may_have_no_ein():
    assert company_data.validate_import(VENDORS, POS) == []                    # S2 has a blank tax_id


def test_a_bad_routing_number_names_its_row_and_column():
    errors = company_data.validate_import(VENDORS.replace("121000358", "121000359"), POS)   # wrong check digit
    assert any(e.startswith("vendors.csv row 2, routing_number:") for e in errors)


def test_a_duplicate_po_names_both_rows():
    errors = company_data.validate_import(VENDORS, POS + "PO-2026-0007,S1,2026-12-03,More boxes,1000\n")
    assert "purchase_orders.csv row 4, po_number: PO-2026-0007 appears twice (first on row 2)." in errors


def test_a_non_numeric_amount_names_its_row_and_column():
    errors = company_data.validate_import(VENDORS, POS.replace("1200.50", "about 1.2k"))
    assert any(e.startswith("purchase_orders.csv row 3, amount_ex_tax:") for e in errors)


def test_a_po_for_an_unknown_supplier_is_refused():
    errors = company_data.validate_import(VENDORS, POS.replace(",S2,", ",S9,"))
    assert any(e.startswith("purchase_orders.csv row 3, vendor_id:") for e in errors)


def test_the_templates_pass_validation():
    assert company_data.validate_import(company_data.VENDORS_TEMPLATE, company_data.POS_TEMPLATE) == []


# ---------------- importing and going back ----------------
def test_a_refused_import_changes_nothing(fresh_db):
    before = store.vendors(fresh_db), store.purchase_orders(fresh_db), store.ledger(fresh_db)
    errors = company_data.import_own_data(fresh_db, VENDORS, POS.replace("5000", "lots"))
    assert errors
    assert (store.vendors(fresh_db), store.purchase_orders(fresh_db), store.ledger(fresh_db)) == before
    assert not company_data.company(fresh_db)["uses_own_data"]


def test_import_replaces_the_demo_data_and_going_back_restores_it(fresh_db):
    company_data.set_company(fresh_db, ACME)
    assert company_data.import_own_data(fresh_db, VENDORS, POS) == []
    assert [v["vendor_id"] for v in store.vendors(fresh_db)] == ["S1", "S2"]
    pos = {p["po_number"]: p for p in store.purchase_orders(fresh_db)}
    assert set(pos) == {"PO-2026-0007", "PO-2026-0008"}                  # normalised, so printed POs match
    assert pos["PO-2026-0008"]["amount_ex_tax"] == 1200.5 and pos["PO-2026-0007"]["status"] == "Open"
    assert store.ledger(fresh_db) == [] and company_data.company(fresh_db)["uses_own_data"]

    company_data.use_demo_data(fresh_db)
    assert len(store.vendors(fresh_db)) == 13 and len(store.purchase_orders(fresh_db)) == 2074
    back = company_data.company(fresh_db)
    assert (back["name"], back["uses_own_data"], back["ap_email"]) == (BUYER["name"], False, "")   # the demo company


def test_a_reset_keeps_your_own_data_and_clears_the_work(fresh_db):
    company_data.import_own_data(fresh_db, VENDORS, POS)
    file = "01_litware_clean_po_match.pdf"
    run(pdf(file), file, db=fresh_db, today=TODAY, fields_override=golden(file))
    store.reset(fresh_db)
    assert [v["vendor_id"] for v in store.vendors(fresh_db)] == ["S1", "S2"] and store.runs(fresh_db) == []


def test_emails_to_vendors_are_signed_by_your_company(fresh_db):
    company_data.set_company(fresh_db, ACME)
    file = "08_fabrikam_tax_error.pdf"                                   # REJECT: the pipeline drafts the email
    reject = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override={**golden(file), "bill_to": ACME})
    assert reject["message"].endswith("Accounts Payable, " + ACME)
    file = "13_adatum_missing_number.pdf"                                # REVIEW: the template email
    review = run(pdf(file), file, db=fresh_db, today=TODAY, fields_override={**golden(file), "bill_to": ACME})
    assert assist.template_email(review).endswith("Accounts Payable, " + ACME)
    assert assist.email_facts(review)["company"] == ACME


def test_the_company_survives_a_workspace_reset(fresh_db):
    company_data.set_company(fresh_db, ACME)
    store.reset(fresh_db)
    assert company_data.company(fresh_db)["name"] == ACME


def test_the_ap_email_is_kept_with_the_company(fresh_db):
    assert company_data.company(fresh_db)["ap_email"] == ""
    company_data.set_company(fresh_db, ACME, " AP@Acme.example ")
    assert company_data.company(fresh_db)["ap_email"] == "ap@acme.example"


def test_an_ap_email_must_look_like_one(fresh_db):
    with pytest.raises(ValueError, match="email address"):
        company_data.set_company(fresh_db, ACME, "ap at acme")
    assert company_data.company(fresh_db)["ap_email"] == ""
