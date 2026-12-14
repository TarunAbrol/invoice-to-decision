"""Build the demo company from Wide World Importers (WWI) purchasing data, adapted for India.

    python tools/build_wwi_data.py      # reads data/wwi/source, writes data/*.csv

Input: the tables decoded from Microsoft's sample by tools/wwi_bacpac.py. Output: the vendor master, purchase
orders, their lines and the seed ledger the app loads into every new workspace. The result is the same on every
run (no randomness), and tests/test_wwi_data.py checks that the committed files match it.

What changes from WWI, and why:
- money: US dollars x 85 = rupees, with 18% GST (WWI used US sales tax);
- dates: moved forward by a fixed number of days so WWI's last day (31 May 2016) becomes 11 Dec 2026;
- suppliers: given Indian cities, states, GSTINs (PAN-shaped, valid check character) and IFSC codes (Woodgrove
  Bank, WWI's fictional bank, gets the code WGBK; the branch part is WWI's own 6-digit bank code);
- invoice numbers: a per-supplier, per-financial-year series (LIT/2026/0142), as GST requires, because WWI's own
  numbers repeat;
- which POs are open: the last 30 days of orders are open and not yet billed (their invoices are what arrives in
  the inbox), plus the scenario POs below that the 13 sample invoices are built on.
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # run as a script: make the engine package importable
    sys.path.insert(0, str(ROOT))
SOURCE = ROOT / "data" / "wwi" / "source"
OUT = ROOT / "data"

USD_TO_INR = 85
GST_RATE = 0.18
SHIFT = date(2026, 12, 11) - date(2016, 5, 31)   # WWI's last day lands on 11 Dec 2026
OPEN_FROM = date(2026, 11, 12)                    # POs dated on or after this (the last 30 days) are open

BUYER = {
    "name": "Wide World Importers India Pvt Ltd",
    "gstin": "29AAACW4127K1Z3",
    "state_code": "29",  # Karnataka
}
BUYER_ADDRESS = "3rd Floor, 42 Richmond Road, Bengaluru 560025"

# WWI SupplierID -> how the supplier looks in India. Names keep WWI's brands with an Indian legal form.
SUPPLIERS = {
    1: dict(name="A Datum Corporation", prefix="ADC", city="Bengaluru", state="29", std="80",
            address="17 Hosur Main Road, Bommanahalli, Bengaluru 560068", pan="AAACA1037K"),
    2: dict(name="Contoso Pvt Ltd", prefix="CON", city="Bengaluru", state="29", std="80",
            address="Unit 5, Embassy Tech Square, Outer Ring Road, Bengaluru 560103", pan="AAACC2074L"),
    3: dict(name="Consolidated Messenger", prefix="CMS", city="Bengaluru", state="29", std="80",
            address="88 Old Airport Road, HAL 2nd Stage, Bengaluru 560008", pan="AAFCC3111M"),
    4: dict(name="Fabrikam Pvt Ltd", prefix="FAB", city="Tiruppur", state="33", std="421",
            address="SF 142, Avinashi Road, Tiruppur 641603", pan="AAACF4148N"),
    # GRD, not GDI: its invoices are the scanned samples, and older Tesseract reads a capital I before a slash as l.
    5: dict(name="Graphic Design Institute", prefix="GRD", city="Kochi", state="32", std="484",
            address="2nd Floor, Infopark Phase 1, Kakkanad, Kochi 682042", pan="AAFCG5185E"),
    6: dict(name="Humongous Insurance", prefix="HUM", city="Mumbai", state="27", std="22",
            address="11th Floor, Nariman Bhavan, Nariman Point, Mumbai 400021", pan="AAACH6222Q"),
    7: dict(name="Litware Pvt Ltd", prefix="LIT", city="Bengaluru", state="29", std="80",
            address="Plot 31, Peenya Industrial Area Phase 2, Bengaluru 560058", pan="AAACL7259R"),
    8: dict(name="Lucerne Publishing", prefix="LUC", city="New Delhi", state="07", std="11",
            address="B-27, Okhla Industrial Area Phase 1, New Delhi 110020", pan="AAFCL8296S"),
    9: dict(name="Nod Publishers", prefix="NOD", city="Kolkata", state="19", std="33",
            address="6 Camac Street, Kolkata 700017", pan="AAFCN9333T"),
    10: dict(name="Northwind Electric Cars", prefix="NEC", city="Chennai", state="33", std="44",
             address="54 SIDCO Industrial Estate, Ambattur, Chennai 600098", pan="AAFCN1370U"),
    11: dict(name="Trey Research", prefix="TRY", city="Hyderabad", state="36", std="40",
             address="Level 4, Cyber Towers, HITEC City, Hyderabad 500081", pan="AAFCT1407V"),
    12: dict(name="The Phone Company", prefix="TPC", city="Gurugram", state="06", std="124",
             address="SCO 18, Sector 14, Gurugram 122001", pan="AAFCT1444W"),
    13: dict(name="Woodgrove Bank", prefix="WGB", city="Mumbai", state="27", std="22",
             address="Woodgrove House, Bandra Kurla Complex, Mumbai 400051", pan="AAACW1481X"),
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


def rupees(usd: str | float) -> float:
    return round(float(usd) * USD_TO_INR, 2)


def gstin(state: str, pan: str) -> str:
    """State code + PAN + entity number 1 + Z + the check character."""
    from engine.gst import checksum_char

    first14 = f"{state}{pan}1Z"
    return first14 + checksum_char(first14)


def phone(std: str, wwi_phone: str) -> str:
    """WWI's (847) 555-0100 becomes a fictional 55 number on the supplier's Indian city code, keeping WWI's area
    code digits so two suppliers in one city never share a number: Bengaluru +91 80 4755 0100."""
    area, last4 = wwi_phone[1:4], wwi_phone[-4:]
    return f"+91 {std} {area[1:]}55 {last4}" if len(std) == 2 else f"+91 {std} {area[-1]}55 {last4}"


def financial_year(day: date) -> int:
    """Indian financial years start on 1 April: 15 Dec 2026 is in FY 2026, 15 Feb 2027 too."""
    return day.year if day.month >= 4 else day.year - 1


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
    """WWI supplier invoice (transaction id) -> its number in the supplier's per-financial-year series."""
    numbers, counters = {}, defaultdict(int)
    for t in sorted(transactions, key=lambda t: (t["TransactionDate"], int(t["SupplierTransactionID"]))):
        day = shifted(t["TransactionDate"])
        key = (t["SupplierID"], financial_year(day))
        counters[key] += 1
        prefix = SUPPLIERS[int(t["SupplierID"])]["prefix"]
        numbers[int(t["SupplierTransactionID"])] = f"{prefix}/{financial_year(day)}/{counters[key]:04d}"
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
        vendors.append({"vendor_id": f"V{sid:03d}", "vendor_name": p["name"], "gstin": gstin(p["state"], p["pan"]),
                        "city": p["city"], "state_code": p["state"], "bank_account": s["BankAccountNumber"],
                        "ifsc": f"WGBK0{s['BankAccountCode']}", "approved": "yes",
                        "phone_on_file": phone(p["std"], s["PhoneNumber"]), "payment_terms_days": s["PaymentDays"],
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
            price = rupees(line["ExpectedUnitPricePerOuter"])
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
        ledger.append(_ledger_row(f"V{supplier:03d}", f"{SUPPLIERS[supplier]['prefix']}/{financial_year(day)}/0001",
                                  bill["invoice_date"], po_number_for(po_id, source), subtotal, "Approved",
                                  bill["note"]))

    out.mkdir(parents=True, exist_ok=True)
    _write(out / "vendors.csv", vendors)
    _write(out / "purchase_orders.csv", purchase_orders)
    _write(out / "po_lines.csv", po_lines)
    _write(out / "ledger_seed.csv", ledger)


def _ledger_row(vendor_id, invoice_number, invoice_date, po_number, subtotal, status, note) -> dict:
    tax = round(subtotal * GST_RATE, 2)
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
