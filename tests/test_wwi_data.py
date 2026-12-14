"""The demo company built from Wide World Importers: valid Indian identifiers, consistent money and dates,
and committed files that match what the builder produces."""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from engine import config, gst, store
from engine.parse import norm_invoice_no, norm_po
from tools import build_wwi_data as builder

DATA = Path(__file__).resolve().parents[1] / "data"
LATEST = "2026-12-12"


def rows(name: str) -> list[dict]:
    with open(DATA / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


VENDORS, POS, LINES, LEDGER = (rows(n) for n in ("vendors.csv", "purchase_orders.csv", "po_lines.csv",
                                                 "ledger_seed.csv"))


def test_all_thirteen_wwi_suppliers_are_vendors():
    assert len(VENDORS) == 13
    assert {"Litware Pvt Ltd", "Fabrikam Pvt Ltd", "Graphic Design Institute"} <= {v["vendor_name"] for v in VENDORS}


def test_every_gstin_is_valid_and_matches_the_vendor_state():
    for v in VENDORS:
        assert gst.is_valid(v["gstin"]), v
        assert v["gstin"][:2] == v["state_code"], v


def test_the_buyer_is_wide_world_importers_india_with_a_valid_gstin():
    assert config.BUYER == builder.BUYER
    assert gst.is_valid(config.BUYER["gstin"]) and config.BUYER["gstin"][:2] == config.BUYER["state_code"]


def test_every_vendor_has_its_own_phone_number_on_file():
    phones = [v["phone_on_file"] for v in VENDORS]
    assert len(set(phones)) == len(phones) and all(p.startswith("+91 ") for p in phones)


def test_ifsc_codes_have_the_indian_format():
    assert all(re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", v["ifsc"]) for v in VENDORS)


def test_po_numbers_are_unique_and_already_in_normal_form():
    numbers = [p["po_number"] for p in POS]
    assert len(numbers) == len(set(numbers)) == 2074
    assert all(norm_po(n) == n for n in numbers)


def test_each_po_value_is_the_sum_of_its_lines():
    by_po = defaultdict(float)
    for line in LINES:
        assert abs(float(line["quantity"]) * float(line["unit_price"]) - float(line["amount"])) < 0.01, line
        by_po[line["po_number"]] += float(line["amount"])
    assert len(LINES) == 8367
    for p in POS:
        assert abs(by_po[p["po_number"]] - float(p["amount_ex_tax"])) < 0.01, p


def test_ledger_money_is_18_percent_gst_and_adds_up():
    for row in LEDGER:
        subtotal, tax, total = float(row["subtotal"]), float(row["tax"]), float(row["total"])
        assert abs(tax - round(subtotal * 0.18, 2)) < 0.01, row
        assert abs(subtotal + tax - total) < 0.01, row


def test_invoice_numbers_are_unique_per_vendor_after_normalising():
    seen = Counter((r["vendor_id"], norm_invoice_no(r["invoice_number"])) for r in LEDGER)
    assert max(seen.values()) == 1


def test_nothing_is_dated_after_the_scenario_today():
    assert max(p["po_date"] for p in POS) <= LATEST
    assert max(r["invoice_date"] for r in LEDGER) <= LATEST


def test_ledger_rows_point_at_known_vendors_and_pos():
    vendor_ids, po_numbers = {v["vendor_id"] for v in VENDORS}, {p["po_number"] for p in POS}
    assert all(r["vendor_id"] in vendor_ids and r["po_number"] in po_numbers for r in LEDGER)


def test_open_pos_are_unbilled_except_the_planned_part_bill():
    open_pos = {p["po_number"] for p in POS if p["status"] == "Open"}
    billed_open = {r["po_number"] for r in LEDGER if r["po_number"] in open_pos}
    assert billed_open == {builder.po_number_for(po_id) for po_id in builder.PART_BILLS}
    assert len(open_pos) == 50 + len(builder.SCENARIO_POS)


def test_closed_pos_are_fully_billed():
    billed = defaultdict(float)
    for r in LEDGER:
        billed[r["po_number"]] += float(r["subtotal"])
    for p in POS:
        if p["status"] == "Closed":
            assert abs(billed[p["po_number"]] - float(p["amount_ex_tax"])) < 0.01, p


def test_the_committed_files_are_exactly_what_the_builder_makes(tmp_path):
    builder.build(builder.SOURCE, tmp_path)
    for name in ("vendors.csv", "purchase_orders.csv", "po_lines.csv", "ledger_seed.csv"):
        assert (tmp_path / name).read_bytes() == (DATA / name).read_bytes(), name


@pytest.mark.parametrize("po_id", sorted(builder.SCENARIO_POS))
def test_scenario_pos_are_open_and_recent(po_id):
    po = next(p for p in POS if p["po_number"] == builder.po_number_for(po_id))
    assert po["status"] == "Open" and po["po_date"] >= "2026-11-01"


def test_a_workspace_can_list_a_pos_lines(fresh_db):
    po = builder.po_number_for(15)
    lines = store.po_lines(fresh_db, po)
    assert [line["line_no"] for line in lines] == list(range(1, len(lines) + 1))
    assert abs(sum(line["amount"] for line in lines) - next(p["amount_ex_tax"] for p in store.purchase_orders(fresh_db)
                                                            if p["po_number"] == po)) < 0.01
