"""Build the demo company from Wide World Importers (WWI) purchasing data, as Microsoft published it (US).

    python tools/build_wwi_data.py      # reads data/wwi/source, writes data/*.csv

Input: the tables decoded from Microsoft's sample by tools/wwi_bacpac.py. Output: the vendor master, purchase
orders, their lines and the seed ledger the app loads into every new workspace. The result is the same on every
run (no randomness), and tests/test_wwi_data.py checks that the committed files match it.

What is WWI's own, and what is added:
- money: WWI's US dollar prices, and its 15% tax on supplier invoices;
- suppliers: WWI's names, phone numbers, bank accounts, payment terms, and the city, state and ZIP of the bank
  branch WWI lists for them. WWI has no tax IDs or routing numbers: each supplier gets a fictional EIN (with an
  IRS prefix in use) and a routing number with a valid check digit made from WWI's bank code;
- dates: moved forward by a fixed number of days so WWI's last day (31 May 2016) becomes 11 Dec 2026;
- invoice numbers: a per-supplier, per-year series (LIT-2026-0142), because WWI's own numbers repeat;
- which POs are open: the last 30 days of orders are open and not yet billed (their invoices are what arrives in
  the inbox), plus the scenario POs below that the 14 sample invoices are built on.
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # run as a script: make the engine package importable
    sys.path.insert(0, str(ROOT))
SOURCE = ROOT / "data" / "wwi" / "source"
OUT = ROOT / "data"

TAX_RATE = 0.15
SHIFT = date(2026, 12, 11) - date(2016, 5, 31)   # WWI's last day lands on 11 Dec 2026
OPEN_FROM = date(2026, 11, 12)                    # POs dated on or after this (the last 30 days) are open

BUYER = {"name": "Wide World Importers"}
BUYER_ADDRESS = "1 Wide World Way, Suite 14, San Francisco, CA 94129"

# WWI SupplierID -> how the supplier appears on its invoices. Name, street and ZIP are WWI's; the city is its bank
# branch's; the EIN is fictional.
SUPPLIERS = {
    1: dict(name="A Datum Corporation", prefix="ADC", street="183838 Southwest Boulevard, Suite 10",
            city="Zionsville", state="IN", zip="46077", ein="35-1856203"),
    2: dict(name="Contoso, Ltd.", prefix="CON", street="2934 Night Road, Unit 2",
            city="Greenbank", state="WA", zip="98253", ein="91-2074115"),
    3: dict(name="Consolidated Messenger", prefix="CMS", street="894 Market Day Street",
            city="San Francisco", state="CA", zip="94101", ein="94-3111472"),
    4: dict(name="Fabrikam, Inc.", prefix="FAB", street="393999 Woodberg Road, Level 2",
            city="Lakeview Heights", state="KY", zip="40351", ein="61-4148305"),
    # GRD, not GDI: its invoices are the scanned samples, and older Tesseract reads a capital I before a dash as l.
    5: dict(name="Graphic Design Institute", prefix="GRD", street="45th Street",
            city="Lanagan", state="MO", zip="64847", ein="43-5180926"),
    6: dict(name="Humongous Insurance", prefix="HUM", street="9893 Mount Norris Road",
            city="Lancing", state="TN", zip="37770", ein="62-6222531"),
    7: dict(name="Litware, Inc.", prefix="LIT", street="19 Le Church Street, Level 3",
            city="Mokelumne Hill", state="CA", zip="95245", ein="68-7259410"),
    8: dict(name="Lucerne Publishing", prefix="LUC", street="949482 Miller Boulevard, Suite 34",
            city="Jonesborough", state="TN", zip="37659", ein="62-8296174"),
    9: dict(name="Nod Publishers", prefix="NOD", street="389 King Street, Level 1",
            city="Elizabeth City", state="NC", zip="27906", ein="56-9333620"),
    10: dict(name="Northwind Electric Cars", prefix="NEC", street="440 New Road",
             city="Crandon Lakes", state="NJ", zip="07860", ein="22-1370845"),
    11: dict(name="Trey Research", prefix="TRY", street="9401 Polar Avenue, Level 43",
             city="Kadoka", state="SD", zip="57543", ein="46-1407258"),
    12: dict(name="The Phone Company", prefix="TPC", street="339 Toorak Road, Level 83",
             city="Karlstad", state="MN", zip="56732", ein="41-1444763"),
    13: dict(name="Woodgrove Bank", prefix="WGB", street="8488 Vienna Boulevard, Level 3",
             city="San Francisco", state="CA", zip="94101", ein="94-1481036"),
}

# Older WWI POs that the sample invoices are built on: treated as recent and open (new order date, why).
SCENARIO_POS = {
    15: ("2026-11-16", "samples 03 and 04: delivered and billed in parts"),
    20: ("2026-11-27", "sample 07: bank details on the invoice differ"),
    22: ("2026-11-28", "sample 06: scanned, no PO printed, PO inferred"),
    13: ("2026-12-01", "sample 12: phone photo, PO printed"),
    1822: ("2026-11-25", "sample 09: one tax-inclusive total"),
    1828: ("2026-12-03", "sample 13: no invoice number"),
    1: ("2026-11-30", "sample 10: a layout the rules reader doesn't know"),
    30: ("2026-12-02", "sample 11: one bundled line, PO only implied"),
}

# A part-bill already in the ledger before the samples run: PO -> {line number on the PO: quantity billed}.
# PO 15 (47 ride-on sedans and 42 coupes) has all sedans and 12 coupes billed, about 65% of its value.
PART_BILLS = {15: {"lines": {1: 47, 2: 12}, "invoice_date": "2026-11-24",
                   "note": "First part-bill: 47 sedans and 12 coupes delivered"}}


def read_source(name: str, source: Path = SOURCE) -> list[dict]:
    with open(source / f"{name}.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def shifted(iso: str) -> date:
    return date.fromisoformat(iso[:10]) + SHIFT


def dollars(usd: str | float) -> float:
    return round(float(usd), 2)


def routing_number(supplier_id: int, bank_code: str) -> str:
    """A fictional routing number: a Federal Reserve district (01-12), WWI's 6-digit bank code, a check digit."""
    from engine.taxid import routing_check_digit

    first8 = f"{supplier_id % 12 + 1:02d}{bank_code}"
    return first8 + routing_check_digit(first8)


@lru_cache(maxsize=None)
def _po_dates(source: Path = SOURCE) -> dict[int, date]:
    dates = {int(p["PurchaseOrderID"]): shifted(p["OrderDate"]) for p in read_source("Purchasing.PurchaseOrders", source)}
    for po_id, (new_date, _) in SCENARIO_POS.items():
        dates[po_id] = date.fromisoformat(new_date)
    return dates


def po_number_for(po_id: int, source: Path = SOURCE) -> str:
    """PO-<year of the order>-<WWI PurchaseOrderID, 4 digits>."""
    return f"PO-{_po_dates(source)[po_id].year}-{po_id:04d}"


def po_description(lines: list[dict]) -> str:
    first = lines[0]["Description"]
    return first if len(lines) == 1 else f"{first} and {len(lines) - 1} more item{'s' if len(lines) > 2 else ''}"


def invoice_series(transactions: list[dict]) -> dict[int, str]:
    """WWI supplier invoice (transaction id) -> its number in the supplier's per-year series."""
    numbers, counters = {}, defaultdict(int)
    for t in sorted(transactions, key=lambda t: (t["TransactionDate"], int(t["SupplierTransactionID"]))):
        day = shifted(t["TransactionDate"])
        key = (t["SupplierID"], day.year)
        counters[key] += 1
        prefix = SUPPLIERS[int(t["SupplierID"])]["prefix"]
        numbers[int(t["SupplierTransactionID"])] = f"{prefix}-{day.year}-{counters[key]:04d}"
    return numbers


def wwi_invoice_for(po_id: int, source: Path = SOURCE) -> dict:
    """The real WWI supplier invoice for one PO, as it appears in the demo company: its number in the supplier's
    series and its (shifted) date. The sample invoices built on recent open POs use these."""
    invoices = [t for t in read_source("Purchasing.SupplierTransactions", source) if t["TransactionTypeID"] == "5"]
    numbers = invoice_series([t for t in invoices if int(t["PurchaseOrderID"]) not in SCENARIO_POS])
    t = next(t for t in invoices if int(t["PurchaseOrderID"]) == po_id)
    return {"number": numbers[int(t["SupplierTransactionID"])], "date": shifted(t["TransactionDate"]).isoformat()}


def build(source: Path = SOURCE, out: Path = OUT) -> None:
    suppliers = read_source("Purchasing.Suppliers", source)
    categories = {c["SupplierCategoryID"]: c["SupplierCategoryName"].replace(" Supplier", "")
                  for c in read_source("Purchasing.SupplierCategories", source)}
    orders = read_source("Purchasing.PurchaseOrders", source)
    lines_by_po = defaultdict(list)
    for line in read_source("Purchasing.PurchaseOrderLines", source):
        lines_by_po[int(line["PurchaseOrderID"])].append(line)
    invoices = [t for t in read_source("Purchasing.SupplierTransactions", source) if t["TransactionTypeID"] == "5"]
    po_dates = _po_dates(source)

    vendors = []
    for s in suppliers:
        sid = int(s["SupplierID"])
        p = SUPPLIERS[sid]
        vendors.append({"vendor_id": f"V{sid:03d}", "vendor_name": p["name"], "tax_id": p["ein"],
                        "city": p["city"], "state": p["state"], "bank_account": s["BankAccountNumber"],
                        "routing_number": routing_number(sid, s["BankAccountCode"]), "approved": "yes",
                        "phone_on_file": s["PhoneNumber"], "payment_terms_days": s["PaymentDays"],
                        "category": categories[s["SupplierCategoryID"]]})

    open_ids = {int(o["PurchaseOrderID"]) for o in orders
                if po_dates[int(o["PurchaseOrderID"])] >= OPEN_FROM} | set(SCENARIO_POS)
    purchase_orders, po_lines = [], []
    for o in sorted(orders, key=lambda o: int(o["PurchaseOrderID"])):
        po_id = int(o["PurchaseOrderID"])
        lines = sorted(lines_by_po[po_id], key=lambda l: int(l["PurchaseOrderLineID"]))
        number = po_number_for(po_id, source)
        total = 0.0
        for n, line in enumerate(lines, 1):
            price = dollars(line["ExpectedUnitPricePerOuter"])
            amount = round(int(line["OrderedOuters"]) * price, 2)
            total += amount
            po_lines.append({"po_number": number, "line_no": n, "item": line["Description"],
                             "quantity": line["OrderedOuters"], "unit_price": f"{price:.2f}", "amount": f"{amount:.2f}"})
        purchase_orders.append({"po_number": number, "vendor_id": f"V{int(o['SupplierID']):03d}",
                                "po_date": po_dates[po_id].isoformat(), "description": po_description(lines),
                                "amount_ex_tax": f"{total:.2f}", "status": "Open" if po_id in open_ids else "Closed"})

    numbers = invoice_series([t for t in invoices if int(t["PurchaseOrderID"]) not in SCENARIO_POS])
    po_value = {p["po_number"]: float(p["amount_ex_tax"]) for p in purchase_orders}
    ledger = []
    for t in sorted(invoices, key=lambda t: (t["TransactionDate"], int(t["SupplierTransactionID"]))):
        po_id = int(t["PurchaseOrderID"])
        if po_id in open_ids:  # open POs are not billed yet (their invoices are the ones arriving now)
            continue
        number = po_number_for(po_id, source)
        ledger.append(_ledger_row(f"V{int(t['SupplierID']):03d}", numbers[int(t["SupplierTransactionID"])],
                                  shifted(t["TransactionDate"]).isoformat(), number, po_value[number], "Paid",
                                  f"Paid on {shifted(t['FinalizationDate'] or t['TransactionDate']).isoformat()}"))
    for po_id, bill in PART_BILLS.items():
        lines = [l for l in po_lines if l["po_number"] == po_number_for(po_id, source)]
        subtotal = round(sum(qty * float(lines[n - 1]["unit_price"]) for n, qty in bill["lines"].items()), 2)
        supplier = next(int(o["SupplierID"]) for o in orders if int(o["PurchaseOrderID"]) == po_id)
        day = date.fromisoformat(bill["invoice_date"])
        ledger.append(_ledger_row(f"V{supplier:03d}", f"{SUPPLIERS[supplier]['prefix']}-{day.year}-0001",
                                  bill["invoice_date"], po_number_for(po_id, source), subtotal, "Approved",
                                  bill["note"]))

    out.mkdir(parents=True, exist_ok=True)
    _write(out / "vendors.csv", vendors)
    _write(out / "purchase_orders.csv", purchase_orders)
    _write(out / "po_lines.csv", po_lines)
    _write(out / "ledger_seed.csv", ledger)


def _ledger_row(vendor_id, invoice_number, invoice_date, po_number, subtotal, status, note) -> dict:
    tax = round(subtotal * TAX_RATE, 2)
    return {"vendor_id": vendor_id, "invoice_number": invoice_number, "invoice_date": invoice_date,
            "po_number": po_number, "subtotal": f"{subtotal:.2f}", "tax": f"{tax:.2f}",
            "total": f"{subtotal + tax:.2f}", "status": status, "note": note}


def _write(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    build()
    print("Wrote vendors.csv, purchase_orders.csv, po_lines.csv and ledger_seed.csv to", OUT)
