"""Generate the 14 sample invoice PDFs in ./invoices and their ground truth in fixtures/golden_fields.json.

Every invoice is addressed to the demo company (Wide World Importers India) by one of its suppliers, and bills a
real purchase order from data/purchase_orders.csv (built by tools/build_wwi_data.py from Microsoft's sample).
Each one exercises a different path through the decision engine:

  01 Litware          clean PDF, explicit PO, exact match                 -> APPROVE
  02 Fabrikam         six lines, IGST, PO written as PO/2026/2060         -> APPROVE
  03 Northwind Cars   part-bill on a PO that is already 65% billed        -> APPROVE (partial)
  04 Northwind Cars   second part-bill that overshoots the PO             -> REVIEW (over-billing)
  05 Litware          scanned re-send of an invoice already paid          -> REJECT (duplicate)
  06 Graphic Design   scanned, no PO number, two open POs to choose from  -> APPROVE (PO inferred)
  07 Northwind Cars   bank account differs from the vendor master         -> HOLD (possible fraud)
  08 Fabrikam         GST amount does not equal 18% of taxable value      -> REJECT (tax error)
  09 A Datum          tax embedded in a single inclusive total            -> APPROVE (tax back-calculated)
  10-13               the "unseen" set, see tools/make_unseen_invoices.py
  14 A Datum          typed cover letter, then the invoice as a scan      -> APPROVE (both pages read)

Run:  python tools/make_invoices.py      (writes all 14 and the golden fields)
      python tools/make_invoices.py 14   (writes only sample 14 and updates only its golden record)
Needs: reportlab, pillow, numpy, pypdfium2.
"""
from __future__ import annotations

import csv
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # run as a script: make the tools and engine packages importable
    sys.path.insert(0, str(ROOT))

from tools import build_wwi_data as wwi  # noqa: E402

OUT = ROOT / "invoices"
GOLDEN = ROOT / "fixtures" / "golden_fields.json"
BUYER = {**wwi.BUYER, "addr": wwi.BUYER_ADDRESS}
HSN = {"V001": "1806", "V002": "9503", "V004": "6109", "V005": "6912", "V007": "4819", "V010": "9503",
       "V012": "8523"}


def _rows(name: str) -> list[dict]:
    with open(ROOT / "data" / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def vendor(vendor_id: str) -> dict:
    """What a supplier prints on its invoices: name, address, GSTIN and bank details from the vendor master."""
    v = next(r for r in _rows("vendors.csv") if r["vendor_id"] == vendor_id)
    profile = wwi.SUPPLIERS[int(vendor_id[1:])]
    return {"id": vendor_id, "name": v["vendor_name"], "addr": profile["address"], "gstin": v["gstin"],
            "bank": f"Woodgrove Bank, {v['city']}", "acct": v["bank_account"], "ifsc": v["ifsc"],
            "terms": int(v["payment_terms_days"]), "intra": v["state_code"] == BUYER["state_code"]}


def po_lines(po_number: str, quantities: dict[int, int] | None = None) -> list[dict]:
    """The PO's lines as invoice lines; quantities overrides how many of a line are billed (part-bills)."""
    lines = [r for r in _rows("po_lines.csv") if r["po_number"] == po_number]
    out = []
    for r in lines:
        qty = int(r["quantity"]) if quantities is None else quantities.get(int(r["line_no"]))
        if qty:
            out.append({"desc": r["item"], "qty": qty, "rate": float(r["unit_price"])})
    return out


# ---------- formatting helpers ----------
def inr(x: float) -> str:
    """Indian digit grouping: 295000 -> 2,95,000.00"""
    neg = x < 0
    x = abs(round(x, 2))
    whole, frac = f"{x:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts) + "," + tail
    return ("-" if neg else "") + whole + "." + frac


ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
        "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n):
    return ONES[n] if n < 20 else (TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else ""))


def _three(n):
    h, r = divmod(n, 100)
    return ((ONES[h] + " Hundred" + (" " if r else "")) if h else "") + (_two(r) if r else "")


def words(n: int) -> str:
    if n == 0:
        return "Zero"
    out = []
    for div, name in ((10**7, "Crore"), (10**5, "Lakh"), (1000, "Thousand")):
        q, n = divmod(n, div)
        if q:
            out.append(_three(q) + " " + name)
    if n:
        out.append(_three(n))
    return " ".join(out)


def fit(c, text: str, x: float, y: float, width: float, font: str = "Helvetica", size: float = 9) -> None:
    """Draw text, shrinking it (down to 6.5 pt) so a long item name never runs into the next column."""
    while size > 6.5 and stringWidth(text, font, size) > width:
        size -= 0.25
    c.setFont(font, size)
    c.drawString(x, y, text)
    c.setFont(font, 9)


def dmy(iso: str, sep: str = "-") -> str:
    return date.fromisoformat(iso).strftime(f"%d{sep}%m{sep}%Y")


def long_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d %b %Y")


def due(iso: str, days: int) -> str:
    return (date.fromisoformat(iso) + timedelta(days=days)).isoformat()


# ---------- image effects ----------
def render(pdf_path: Path, dpi: int, grey: bool = False) -> list[Image.Image]:
    """Render every page of a PDF to an image."""
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        images = [page.render(scale=dpi / 72, grayscale=grey).to_pil() for page in pdf]
    finally:
        pdf.close()
    return images


def scan(pdf_path: Path, seed: int):
    """Turn a clean PDF into an image-only 'scanned' PDF: slight tilt, noise, blur."""
    rnd = random.Random(seed)
    images = []
    for page in render(pdf_path, 150, grey=True):
        im = page.convert("L").rotate(rnd.uniform(-0.9, 0.9), expand=False, fillcolor=255, resample=Image.BICUBIC)
        arr = np.asarray(im).astype(np.int16)
        noise = np.random.default_rng(seed).normal(0, 9, arr.shape)
        arr = np.clip(arr + noise + 6, 0, 255).astype(np.uint8)  # slight grey paper
        images.append(Image.fromarray(arr).filter(ImageFilter.GaussianBlur(0.45)).convert("RGB"))
    images[0].save(pdf_path, "PDF", resolution=150, save_all=True, append_images=images[1:])


def letter_and_scan(pdf_path: Path, v: dict, seed: int) -> None:
    """Put a typed cover letter in front of a scanned invoice: one PDF, a text page and an image-only page."""
    scan(pdf_path, seed)
    letter = pdf_path.with_name(pdf_path.stem + "_letter.pdf")
    cover_letter(letter, v)
    joined = pdfium.PdfDocument(str(letter))
    scanned = pdfium.PdfDocument(str(pdf_path))
    try:
        joined.import_pages(scanned)
        joined.save(str(pdf_path.with_suffix(".tmp")))
    finally:
        scanned.close()
        joined.close()
    pdf_path.with_suffix(".tmp").replace(pdf_path)
    letter.unlink()


def cover_letter(path: Path, v: dict) -> None:
    """A short typed letter with no invoice number, PO or amount: everything to check is on the scanned page."""
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setFont("Helvetica-Bold", 15)
    c.drawString(20 * mm, H - 22 * mm, v["name"])
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, H - 28 * mm, v["addr"])
    c.setFont("Helvetica", 10.5)
    lines = ["The Accounts Payable team", BUYER["name"], BUYER["addr"], "",
             "Dear Accounts Payable team,", "",
             "Please find our tax invoice for the latest delivery on the next page.",
             "Kindly arrange payment within our usual terms to the bank account you have on file.",
             "If anything on the invoice needs a correction, please write to us before paying.", "",
             "Warm regards,", "Accounts team", v["name"]]
    y = H - 50 * mm
    for line in lines:
        c.drawString(20 * mm, y, line)
        y -= 6.5 * mm
    c.save()


# ---------- layouts ----------
def layout_classic(path, v, inv):
    """Layout A: boxed table, CGST/SGST or IGST rows, 'Invoice No' labels."""
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setFont("Helvetica-Bold", 15)
    c.drawString(20 * mm, H - 22 * mm, v["name"])
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, H - 28 * mm, v["addr"])
    c.drawString(20 * mm, H - 33 * mm, f"GSTIN: {v['gstin']}")
    c.setFont("Helvetica-Bold", 13)
    c.drawRightString(W - 20 * mm, H - 22 * mm, "TAX INVOICE")
    c.setFont("Helvetica", 9.5)
    y = H - 45 * mm
    meta = ([("Invoice No", inv["number"])] if inv.get("number") else []) + [("Invoice Date", dmy(inv["date"]))]
    if inv.get("po"):
        meta.append(("PO No", inv["po"]))
    meta.append(("Due Date", dmy(inv["due"])))
    for k, val in meta:
        c.drawString(W - 80 * mm, y, f"{k}:")
        c.drawString(W - 52 * mm, y, val)
        y -= 5 * mm
    yb = H - 45 * mm
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(20 * mm, yb, "Bill To")
    c.setFont("Helvetica", 9.5)
    c.drawString(20 * mm, yb - 5 * mm, BUYER["name"])
    c.drawString(20 * mm, yb - 10 * mm, BUYER["addr"])
    c.drawString(20 * mm, yb - 15 * mm, f"GSTIN: {BUYER['gstin']}")
    y = H - 75 * mm
    cols = [20, 28, 112, 128, 145, 170]
    heads = ["#", "Description", "HSN", "Qty", "Rate", "Amount"]
    c.setFillColor(colors.HexColor("#E8ECEF"))
    c.rect(18 * mm, y - 2 * mm, W - 36 * mm, 7 * mm, fill=1, stroke=0)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9)
    for x, h in zip(cols, heads):
        c.drawString(x * mm, y, h)
    c.setFont("Helvetica", 9)
    y -= 8 * mm
    for i, ln in enumerate(inv["lines"], 1):
        c.drawString(cols[0] * mm, y, str(i))
        fit(c, ln["desc"], cols[1] * mm, y, 82 * mm)
        c.drawString(cols[2] * mm, y, inv.get("hsn", ""))
        c.drawString(cols[3] * mm, y, f"{ln['qty']:g}")
        c.drawString(cols[4] * mm, y, inr(ln["rate"]))
        c.drawRightString((W / mm - 20) * mm, y, inr(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    c.line(18 * mm, y + 2 * mm, W - 18 * mm, y + 2 * mm)
    y -= 4 * mm
    rows = []
    if inv.get("inclusive"):
        rows.append(("Total (inclusive of GST @ 18%)", inv["total"]))
    else:
        rows.append(("Sub Total", inv["subtotal"]))
        if v["intra"]:
            rows += [("CGST @ 9%", inv["tax"] / 2), ("SGST @ 9%", inv["tax"] / 2)]
        else:
            rows.append(("IGST @ 18%", inv["tax"]))
        rows.append(("Total", inv["total"]))
    for k, val in rows:
        bold = k.startswith("Total")
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 9.5)
        c.drawString(W - 95 * mm, y, k)
        c.drawRightString(W - 20 * mm, y, "Rs. " + inr(val))
        y -= 6 * mm
    c.setFont("Helvetica-Oblique", 8.5)
    c.drawString(20 * mm, y - 2 * mm, f"Amount in words: Rupees {words(int(round(inv['total'])))} Only")
    y -= 16 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(20 * mm, y, "Bank details for payment")
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, y - 5 * mm, f"Bank: {inv.get('bank', v['bank'])}")
    c.drawString(20 * mm, y - 10 * mm, f"A/c No: {inv.get('acct', v['acct'])}")
    c.drawString(20 * mm, y - 15 * mm, f"IFSC: {inv.get('ifsc', v['ifsc'])}")
    c.setFont("Helvetica", 8)
    c.drawString(20 * mm, 20 * mm, "This is a computer generated invoice.")
    c.save()


def layout_letterhead(path, v, inv):
    """Layout B: centred letterhead, 'Bill No.' / 'Your Order Ref', 'Taxable Value', 'Amount Payable'."""
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setFillColor(colors.HexColor("#1F4E3D"))
    c.rect(0, H - 30 * mm, W, 30 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 17)
    c.drawCentredString(W / 2, H - 15 * mm, v["name"].upper())
    c.setFont("Helvetica", 9)
    c.drawCentredString(W / 2, H - 21 * mm, v["addr"] + "  |  GSTIN " + v["gstin"])
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, H - 42 * mm, "INVOICE")
    c.setFont("Helvetica", 9.5)
    c.drawString(20 * mm, H - 50 * mm, f"Bill No. {inv['number']}")
    c.drawString(20 * mm, H - 55 * mm, f"Dated {dmy(inv['date'], '/')}")
    if inv.get("po"):
        c.drawString(20 * mm, H - 60 * mm, f"Your Order Ref: {inv['po']}")
    c.drawString(110 * mm, H - 50 * mm, "Billed to:")
    c.drawString(110 * mm, H - 55 * mm, BUYER["name"])
    c.drawString(110 * mm, H - 60 * mm, "GSTIN " + BUYER["gstin"])
    y = H - 75 * mm
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(20 * mm, y, "Particulars")
    c.drawRightString(W - 20 * mm, y, "Amount (INR)")
    c.line(20 * mm, y - 2 * mm, W - 20 * mm, y - 2 * mm)
    c.setFont("Helvetica", 9.5)
    y -= 8 * mm
    for ln in inv["lines"]:
        fit(c, f"{ln['desc']} ({ln['qty']:g} @ {inr(ln['rate'])})", 20 * mm, y, 125 * mm, size=9.5)
        c.drawRightString(W - 20 * mm, y, inr(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    y -= 4 * mm
    c.line(110 * mm, y + 3 * mm, W - 20 * mm, y + 3 * mm)
    rows = [("Taxable Value", inv["subtotal"])]
    if v["intra"]:
        rows += [("CGST @ 9%", inv["tax"] / 2), ("SGST @ 9%", inv["tax"] / 2)]
    else:
        rows.append(("IGST @ 18%", inv["tax"]))
    rows.append(("Amount Payable", inv["total"]))
    for k, val in rows:
        c.setFont("Helvetica-Bold" if k == "Amount Payable" else "Helvetica", 9.5)
        c.drawString(110 * mm, y, k)
        c.drawRightString(W - 20 * mm, y, inr(val))
        y -= 6 * mm
    y -= 8 * mm
    if inv.get("notice"):
        c.setFillColor(colors.HexColor("#B00020"))
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(20 * mm, y, inv["notice"])
        c.setFillColor(colors.black)
        y -= 8 * mm
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(20 * mm, y, "Remit to")
    c.setFont("Helvetica", 9.5)
    c.drawString(20 * mm, y - 5 * mm, f"{inv.get('bank', v['bank'])}")
    c.drawString(20 * mm, y - 10 * mm, f"Account No. {inv.get('acct', v['acct'])}   IFSC {inv.get('ifsc', v['ifsc'])}")
    c.drawString(20 * mm, y - 18 * mm, f"Payment due by {dmy(inv['due'], '/')}.")
    c.save()


def layout_services(path, v, inv):
    """Layout C: modern style, 'Invoice #', 'Customer PO', units x price, 'Grand Total'."""
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setFont("Helvetica-Bold", 20)
    c.setFillColor(colors.HexColor("#2B3A67"))
    c.drawString(20 * mm, H - 25 * mm, v["name"].split()[0])
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 8.5)
    c.drawString(20 * mm, H - 31 * mm, v["name"] + " | " + v["addr"])
    c.drawString(20 * mm, H - 35 * mm, "GSTIN " + v["gstin"] + " | PAN " + v["gstin"][2:12])
    c.setFont("Helvetica", 9.5)
    info = [("Invoice #", inv["number"]), ("Invoice Date", long_date(inv["date"])),
            ("Customer PO", inv.get("po", "-")), ("Terms", f"Net {v['terms']}")]
    y = H - 48 * mm
    for k, val in info:
        c.drawString(20 * mm, y, k)
        c.drawString(55 * mm, y, val)
        y -= 5 * mm
    c.drawString(120 * mm, H - 48 * mm, "Customer")
    c.drawString(120 * mm, H - 53 * mm, BUYER["name"])
    c.drawString(120 * mm, H - 58 * mm, "GSTIN " + BUYER["gstin"])
    y = H - 80 * mm
    c.setFont("Helvetica-Bold", 9)
    for x, h in [(20, "Item"), (115, "Units"), (135, "Unit price"), (170, "Line total")]:
        c.drawString(x * mm, y, h)
    c.setFont("Helvetica", 9)
    y -= 7 * mm
    for ln in inv["lines"]:
        fit(c, ln["desc"], 20 * mm, y, 92 * mm)
        c.drawString(115 * mm, y, f"{ln['qty']:g}")
        c.drawString(135 * mm, y, inr(ln["rate"]))
        c.drawRightString(W - 20 * mm, y, inr(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    y -= 6 * mm
    for k, val in [("Subtotal", inv["subtotal"]), ("IGST (18%)", inv["tax"]), ("Grand Total", inv["total"])]:
        c.setFont("Helvetica-Bold" if k == "Grand Total" else "Helvetica", 9.5)
        c.drawString(120 * mm, y, k)
        c.drawRightString(W - 20 * mm, y, "INR " + inr(val))
        y -= 6 * mm
    y -= 10 * mm
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, y, f"Please pay to {v['bank']}, A/c {inv.get('acct', v['acct'])}, IFSC {inv.get('ifsc', v['ifsc'])}")
    c.save()


# ---------- invoice definitions ----------
def money(lines, tax_rate=0.18, tax_override=None):
    sub = round(sum(l["qty"] * l["rate"] for l in lines), 2)
    tax = round(sub * tax_rate, 2) if tax_override is None else tax_override
    return sub, tax, round(sub + tax, 2)


def invoice(v: dict, number: str | None, iso_date: str, po: str | None, lines: list[dict], **extra) -> dict:
    """One invoice's printed content, with the money worked out from its lines."""
    s, t, tot = money(lines, tax_override=extra.pop("tax", None))
    return dict(number=number, date=iso_date, due=due(iso_date, v["terms"]), po=po, lines=lines, subtotal=s, tax=t,
                total=tot, hsn=HSN.get(v["id"], ""), **extra)


def core_specs() -> list[tuple]:
    """(file, vendor, layout, invoice, effect) for samples 01-09."""
    lit, fab, nec, gdi, adc = (vendor(i) for i in ("V007", "V004", "V010", "V005", "V001"))
    specs = []

    real = wwi.wwi_invoice_for(2061)
    specs.append(("01_litware_clean_po_match.pdf", lit, layout_classic,
                  invoice(lit, real["number"], real["date"], "PO-2026-2061", po_lines("PO-2026-2061")), None))

    real = wwi.wwi_invoice_for(2060)
    specs.append(("02_fabrikam_multiline_igst.pdf", fab, layout_services,
                  invoice(fab, real["number"], real["date"], "PO/2026/2060", po_lines("PO-2026-2060")), None))

    # PO-2026-0015: 47 sedans and 42 coupes; the seed ledger already billed all sedans and 12 coupes.
    specs.append(("03_northwind_cars_partial_bill.pdf", nec, layout_letterhead,
                  invoice(nec, "NEC/2026/0002", "2026-12-05", "PO-2026-0015", po_lines("PO-2026-0015", {2: 20})),
                  None))
    specs.append(("04_northwind_cars_over_billing.pdf", nec, layout_letterhead,
                  invoice(nec, "NEC/2026/0003", "2026-12-07", "PO-2026-0015", po_lines("PO-2026-0015", {2: 32})),
                  None))

    # Already paid as LIT/2026/0179 (seed ledger); the re-sent scan prints the number differently.
    specs.append(("05_litware_scanned_duplicate.pdf", lit, layout_classic,
                  invoice(lit, "LIT-2026-179", "2026-11-05", "PO-2026-2013", po_lines("PO-2026-2013")), "scan"))

    specs.append(("06_graphic_design_scanned_no_po.pdf", gdi, layout_classic,
                  invoice(gdi, "GRD/2026/0087", "2026-12-09", None, po_lines("PO-2026-0022")), "scan"))

    specs.append(("07_northwind_cars_bank_changed.pdf", nec, layout_letterhead,
                  invoice(nec, "NEC/2026/0004", "2026-12-08", "PO-2026-0020", po_lines("PO-2026-0020"),
                          notice="IMPORTANT: Please note our new bank account details below for all future payments.",
                          bank="ICICI Bank, Anna Nagar", acct="39871234500", ifsc="ICIC0004567"), None))

    lines = po_lines("PO-2026-2070")
    correct_tax = round(money(lines)[0] * 0.18, 2)
    real = wwi.wwi_invoice_for(2070)
    specs.append(("08_fabrikam_tax_error.pdf", fab, layout_services,
                  invoice(fab, real["number"], real["date"], "PO-2026-2070", lines, tax=correct_tax + 2000), None))

    inclusive = round(169575 * 1.18, 2)  # PO-2026-1822: 19 cartons of chilli chocolates, Rs 1,69,575 before GST
    specs.append(("09_adatum_tax_inclusive.pdf", adc, layout_classic,
                  dict(invoice(adc, "ADC/2026/0004", "2026-12-03", "PO-2026-1822",
                               [{"desc": "Novelty chilli chocolates 500g (19 cartons) incl. GST", "qty": 1,
                                 "rate": inclusive}]),
                       subtotal=inclusive, tax=0, total=inclusive, inclusive=True), None))
    return specs


def mixed_specs() -> list[tuple]:
    """Sample 14: a cover letter in front of a scanned invoice, billing an open PO with nothing billed yet."""
    adc = vendor("V001")
    return [("14_adatum_cover_letter_and_scan.pdf", adc, layout_classic,
             invoice(adc, "ADC/2026/0005", "2026-12-10", "PO-2026-1828", po_lines("PO-2026-1828")), "letter")]


# ---------- ground truth ----------
def golden(file: str, v: dict, inv: dict, layout: str, effect: str | None, sample_set: str) -> dict:
    """What is printed on one invoice, in the shape fixtures/golden_fields.json uses."""
    total = inv["total"]
    if inv.get("inclusive"):
        subtotal = round(total / 1.18, 2)
        tax_total, tax_lines = round(total - subtotal, 2), []
    else:
        subtotal, tax_total = inv["subtotal"], round(inv["tax"], 2)
        if v["intra"]:
            tax_lines = [{"type": "CGST", "rate": 9, "amount": round(inv["tax"] / 2, 2)},
                         {"type": "SGST", "rate": 9, "amount": round(inv["tax"] / 2, 2)}]
        else:
            tax_lines = [{"type": "IGST", "rate": 18, "amount": tax_total}]
    fields = {
        "vendor_name": v["name"], "vendor_gstin": v["gstin"], "buyer_gstin": BUYER["gstin"],
        "invoice_number": inv.get("number"), "invoice_date": inv["date"],
        "due_date": None if layout == "services" else inv["due"],
        "po_number_printed": inv.get("po"), "currency": "INR",
        "line_items": [{"description": l["desc"], "quantity": l["qty"], "unit_price": l["rate"],
                        "amount": round(l["qty"] * l["rate"], 2)} for l in inv["lines"]],
        "subtotal": subtotal, "tax_lines": tax_lines, "tax_total": tax_total, "total": total,
        "tax_inclusive": bool(inv.get("inclusive")),
        "bank_account": inv.get("acct", v["acct"]), "ifsc": inv.get("ifsc", v["ifsc"]),
        "bank_change_notice": bool(inv.get("notice")),
    }
    return {"file": file, "layout": layout, "scanned": effect is not None, "set": sample_set, "fields": fields}


GOLDEN_ABOUT = ("Ground truth for the 14 sample invoices: what is printed on each PDF, after one normalisation (a "
                "tax-inclusive total is split into taxable value and GST at 18%). Amounts in rupees. poNumberPrinted "
                "is exactly as printed; compare it after PO normalisation. set: 'core' (01-09 and 14) are cases the "
                "rules reader was written for; 'unseen' (10-13) use layouts and situations it was not written for. "
                "Generated by tools/make_invoices.py.")


def write_all(only: str | None = None) -> None:
    """Write every sample, or only those whose file name starts with `only` (other golden records are kept)."""
    from tools import make_unseen_invoices as unseen

    OUT.mkdir(exist_ok=True)
    records = {g["file"]: g for g in json.loads(GOLDEN.read_text(encoding="utf-8"))["invoices"]} if only else {}
    for sample_set, specs, seed in (("core", core_specs(), 100), ("unseen", unseen.specs(), 300),
                                    ("core", mixed_specs(), 500)):
        for i, (file, v, layout, inv, effect) in enumerate(specs):
            if only and not file.startswith(only):
                continue
            path = OUT / file
            layout(path, v, inv)
            if effect == "scan":
                scan(path, seed=seed + i)
            elif effect == "photo":
                unseen.phone_photo(path, seed=seed + i)
            elif effect == "letter":
                letter_and_scan(path, v, seed=seed + i)
            name = layout.__name__.removeprefix("layout_")
            records[file] = golden(file, v, inv, name, effect, sample_set)
            print("wrote", path.relative_to(ROOT))
    ordered = [records[f] for f in sorted(records)]
    GOLDEN.write_bytes((json.dumps({"_about": GOLDEN_ABOUT, "invoices": ordered}, indent=2, ensure_ascii=False)
                        + "\n").encode("utf-8"))
    print("wrote", GOLDEN.relative_to(ROOT))


if __name__ == "__main__":
    write_all(sys.argv[1] if len(sys.argv) > 1 else None)
