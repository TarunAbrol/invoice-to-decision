"""Admin and Clerk (SPEC 17): a Clerk processes invoices and adds notes; only an Admin clears the review queue,
changes Settings, imports data or resets. The engine checks the role itself, so a screen that showed the wrong
button still couldn't do it (and in Supabase the database checks it again)."""
from pathlib import Path

import pytest

from engine import company_data, queue, store, teams
from engine.pipeline import run

from conftest import TODAY, golden, pdf

OVER_PO = "04_northwind_cars_over_billing.pdf"     # goes to review: it bills more than its PO allows
VENDORS = ("vendor_id,vendor_name,tax_id,bank_account,routing_number\n"
           "S1,Bayside Packaging LLC,94-3187265,40012345678,121000358\n")
POS = "po_number,vendor_id,po_date,description,amount_ex_tax\nPO-2026-0007,S1,2026-12-01,Corrugated boxes,5000\n"


class ClerkWorkspace(type(Path())):
    """A local workspace used by a Clerk. On the live site the role comes with the person's db.Tenant."""
    role = "clerk"


@pytest.fixture
def clerk_db(fresh_db):
    return ClerkWorkspace(fresh_db)


def queued(db) -> dict:
    run(pdf(OVER_PO), OVER_PO, db=db, today=TODAY, fields_override=golden(OVER_PO))
    [item] = queue.open_items(db)
    return item


def test_a_clerk_can_process_and_add_notes(clerk_db):
    item = queued(clerk_db)
    queue.resolve(clerk_db, item["run_id"], "note", "Asked the buyer about the extra boxes")
    [note] = store.resolutions(clerk_db, item["run_id"])
    assert (note["action"], note["reason"]) == ("note", "Asked the buyer about the extra boxes")


def test_a_note_keeps_the_item_open(fresh_db):
    item = queued(fresh_db)
    queue.resolve(fresh_db, item["run_id"], "note", "Waiting for the buyer")
    assert [i["run_id"] for i in queue.open_items(fresh_db)] == [item["run_id"]]
    queue.resolve(fresh_db, item["run_id"], "reject", "Over the PO, sent back")     # an Admin still clears it
    assert queue.open_items(fresh_db) == []


def test_a_clerk_cannot_clear_the_queue(clerk_db):
    item = queued(clerk_db)
    assert item["actions"]
    for action in item["actions"]:
        with pytest.raises(teams.NotAllowed, match="Only an Admin"):
            queue.resolve(clerk_db, item["run_id"], action, "Looks fine to me", confirmed_call=True)
    assert [i["run_id"] for i in queue.open_items(clerk_db)] == [item["run_id"]]
    assert store.resolutions(clerk_db, item["run_id"]) == []


def test_a_clerk_cannot_change_settings_import_or_reset(clerk_db):
    queued(clerk_db)
    before = company_data.company(clerk_db), store.vendors(clerk_db), store.runs(clerk_db)
    for change in (lambda: company_data.set_company(clerk_db, "Acme Traders Inc."),
                   lambda: company_data.import_own_data(clerk_db, VENDORS, POS),
                   lambda: company_data.use_demo_data(clerk_db),
                   lambda: store.reset(clerk_db)):
        with pytest.raises(teams.NotAllowed, match="Only an Admin"):
            change()
    assert (company_data.company(clerk_db), store.vendors(clerk_db), store.runs(clerk_db)) == before


def test_a_signed_in_person_has_the_role_of_their_membership():
    assert teams.role_of(Path("w.db")) == "admin"                                  # a local file is one person
    from engine.db import Tenant
    assert teams.role_of(Tenant("x", "Ben", "clerk")) == "clerk"
