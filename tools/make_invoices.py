"""Generate the demo invoice PDFs in ./invoices.

Nine invoices, three different vendor layouts, two of them scanned images.
Each one exercises a different path through the decision engine:

  01 Apex      clean PDF, explicit PO, exact match              -> APPROVE
  02 Cobalt    multi-line services, IGST, PO written differently -> APPROVE
  03 Brightline part-bill on a PO that is already 60% billed     -> APPROVE (partial)
  04 Brightline second part-bill that overshoots the PO          -> REVIEW (over-billing)
  05 Apex      scanned re-send of an invoice already paid        -> REJECT (duplicate)
  06 Delta     scanned, no PO number, two open POs to choose from -> APPROVE (PO inferred)
  07 Evergreen bank account differs from vendor master           -> HOLD (possible fraud)
  08 Cobalt    GST amount does not equal 18% of taxable value    -> REJECT (tax error)
  09 Granite   tax embedded in a single inclusive total          -> APPROVE (tax back-calculated)

Run:  python tools/make_invoices.py
Needs: reportlab, pillow, numpy, and poppler (pdftoppm) for the scanned copies.
"""
from __future__ import annotations

import os
import random
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "invoices"
OUT.mkdir(exist_ok=True)

BUYER = {
    "name": "Northwind Retail Pvt Ltd",
    "addr": "4th Floor, 18 Residency Road, Bengaluru 560025",
    "gstin": "29AACCN4821K1Z9",
}

VENDORS = {
    "V001": dict(name="Apex Packaging Solutions Pvt Ltd", addr="Plot 22, Peenya Industrial Area, Bengaluru 560058",
                 gstin="29AAECA7731B1ZW", bank="HDFC Bank, Peenya", acct="50100234567812", ifsc="HDFC0001234"),
    "V002": dict(name="Brightline Logistics LLP", addr="B-14, Okhla Phase II, New Delhi 110020",
                 gstin="07AAJFB5520C1ZX", bank="Axis Bank, Okhla", acct="912020045678123", ifsc="UTIB0000456"),
    "V003": dict(name="Cobalt IT Services Pvt Ltd", addr="Office 702, Baner Road, Pune 411045",
                 gstin="27AACCC9014D1Z0", bank="ICICI Bank, Baner", acct="001105023456", ifsc="ICIC0000011"),
    "V004": dict(name="Delta Office Supplies", addr="SCO 41, Sector 29, Gurugram 122001",
                 gstin="06AAEFD3318E1ZY", bank="Kotak Mahindra Bank, Gurugram", acct="3412567890", ifsc="KKBK0004261"),
    "V005": dict(name="Evergreen Facility Management Pvt Ltd", addr="77 Hosur Road, Bengaluru 560068",
                 gstin="29AAECE2207G1ZX", bank="HDFC Bank, Koramangala", acct="50200087654321", ifsc="HDFC0000789"),
    "V006": dict(name="Granite Print House", addr="11 Sajjan Rao Circle, Bengaluru 560004",
                 gstin="29ABFPG6645H1ZH", bank="State Bank of India, VV Puram", acct="20345678901", ifsc="SBIN0040567"),
}


# ---------- helpers ----------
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


def scan(pdf_path: Path, seed: int):
    """Turn a clean PDF into an image-only 'scanned' PDF: slight tilt, noise, blur."""
    rnd = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", "150", "-gray", "-png", str(pdf_path), f"{tmp}/p"], check=True)
        pages = sorted(Path(tmp).glob("p*.png"))
        imgs = []
        for p in pages:
            im = Image.open(p).convert("L")
            im = im.rotate(rnd.uniform(-0.9, 0.9), expand=False, fillcolor=255, resample=Image.BICUBIC)
            arr = np.asarray(im).astype(np.int16)
            noise = np.random.default_rng(seed).normal(0, 9, arr.shape)
            arr = np.clip(arr + noise + 6, 0, 255).astype(np.uint8)  # slight grey paper
            im = Image.fromarray(arr).filter(ImageFilter.GaussianBlur(0.45))
            imgs.append(im.convert("RGB"))
        imgs[0].save(pdf_path, "PDF", resolution=150, save_all=True, append_images=imgs[1:])


# ---------- layouts ----------
def layout_classic(path, v, inv):
    """Layout A: boxed table, CGST/SGST split, 'Invoice No' labels."""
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
    meta = ([("Invoice No", inv["number"])] if inv.get("number") else []) + [("Invoice Date", inv["date_str"])]
    if inv.get("po"):
        meta.append(("PO No", inv["po"]))
    meta.append(("Due Date", inv["due_str"]))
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
    # table
    y = H - 75 * mm
    cols = [20, 30, 110, 128, 145, 170]
    heads = ["#", "Description", "HSN/SAC", "Qty", "Rate", "Amount"]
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
        c.drawString(cols[1] * mm, y, ln["desc"])
        c.drawString(cols[2] * mm, y, ln.get("hsn", ""))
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
        if inv["tax_mode"] == "intra":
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
    c.drawString(20 * mm, 20 * mm, "This is a computer generated invoice. Subject to Bengaluru jurisdiction.")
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
    c.drawString(20 * mm, H - 55 * mm, f"Dated {inv['date_str']}")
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
        c.drawString(20 * mm, y, ln["desc"])
        c.drawRightString(W - 20 * mm, y, inr(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    y -= 4 * mm
    c.line(110 * mm, y + 3 * mm, W - 20 * mm, y + 3 * mm)
    rows = [("Taxable Value", inv["subtotal"])]
    if inv["tax_mode"] == "intra":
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
    c.drawString(20 * mm, y - 18 * mm, f"Payment due by {inv['due_str']}.")
    c.save()


def layout_services(path, v, inv):
    """Layout C: IT services style, 'Invoice #', 'Customer PO', hours x rate, 'Grand Total'."""
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setFont("Helvetica-Bold", 20)
    c.setFillColor(colors.HexColor("#2B3A67"))
    c.drawString(20 * mm, H - 25 * mm, "Cobalt")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 8.5)
    c.drawString(20 * mm, H - 31 * mm, v["name"] + " | " + v["addr"])
    c.drawString(20 * mm, H - 35 * mm, "GSTIN " + v["gstin"] + " | PAN " + v["gstin"][2:12])
    c.setFont("Helvetica", 9.5)
    info = [("Invoice #", inv["number"]), ("Invoice Date", inv["date_str"]),
            ("Customer PO", inv.get("po", "-")), ("Terms", "Net 30")]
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
    for x, h in [(20, "Service"), (115, "Units"), (135, "Unit price"), (170, "Line total")]:
        c.drawString(x * mm, y, h)
    c.setFont("Helvetica", 9)
    y -= 7 * mm
    for ln in inv["lines"]:
        c.drawString(20 * mm, y, ln["desc"])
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


def build():
    specs = []

    l = [dict(desc="5-ply corrugated box 18x12x12 in", hsn="4819", qty=5000, rate=50)]
    s, t, tot = money(l)
    specs.append(("01_apex_clean_po_match.pdf", "V001", layout_classic, dict(
        number="APX-0057", date_str="08-12-2026", due_str="07-01-2027", po="PO-2026-0141",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="intra"), False))

    l = [dict(desc="Laptop AMC - 12 months (60 devices)", qty=60, rate=3000),
         dict(desc="On-site support engineer (hours)", qty=40, rate=1500)]
    s, t, tot = money(l)
    specs.append(("02_cobalt_services_multiline.pdf", "V003", layout_services, dict(
        number="CIS-INV-2026-311", date_str="05 Dec 2026", due_str="04 Jan 2027", po="PO/2026/0155",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="inter"), False))

    l = [dict(desc="Line-haul freight BLR-DEL, 6 trips (01-06 Dec)", qty=6, rate=20000)]
    s, t, tot = money(l)
    specs.append(("03_brightline_partial_bill.pdf", "V002", layout_letterhead, dict(
        number="BL-1203", date_str="07/12/2026", due_str="21/01/2027", po="PO-2026-0150",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="inter"), False))

    l = [dict(desc="Line-haul freight BLR-DEL, 9 trips (07-15 Dec)", qty=9, rate=20000),
         dict(desc="Detention charges at consignee", qty=1, rate=10000)]
    s, t, tot = money(l)
    specs.append(("04_brightline_over_billing.pdf", "V002", layout_letterhead, dict(
        number="BL-1219", date_str="10/12/2026", due_str="24/01/2027", po="PO-2026-0150",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="inter"), False))

    l = [dict(desc="5-ply corrugated box 18x12x12 in", hsn="4819", qty=2000, rate=50)]
    s, t, tot = money(l)
    specs.append(("05_apex_scanned_duplicate.pdf", "V001", layout_classic, dict(
        number="APX/42", date_str="30-11-2026", due_str="30-12-2026", po="PO-2026-0120",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="intra"), True))

    l = [dict(desc="Ergonomic chair model EC-2", hsn="9401", qty=12, rate=4800),
         dict(desc="Delivery and assembly", hsn="9987", qty=1, rate=0 + 800)]
    s, t, tot = money(l)
    specs.append(("06_delta_scanned_no_po.pdf", "V004", layout_classic, dict(
        number="DOS/2026/0877", date_str="09-12-2026", due_str="24-12-2026", po=None,
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="inter"), True))

    l = [dict(desc="Housekeeping services - December 2026 (6 staff)", qty=1, rate=145000)]
    s, t, tot = money(l)
    specs.append(("07_evergreen_bank_changed.pdf", "V005", layout_letterhead, dict(
        number="EFM/2026/1142", date_str="04/12/2026", due_str="03/01/2027", po="PO-2026-0148",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="intra",
        notice="IMPORTANT: Please note our new bank account details below for all future payments.",
        bank="ICICI Bank, MG Road", acct="39871234500", ifsc="ICIC0004567"), False))

    l = [dict(desc="Cloud backup subscription - 12 months (2 TB)", qty=12, rate=10000)]
    s, _, _ = money(l)
    bad_tax = 23600.0  # should be 21,600
    specs.append(("08_cobalt_tax_error.pdf", "V003", layout_services, dict(
        number="CIS-INV-2026-318", date_str="06 Dec 2026", due_str="05 Jan 2027", po="PO-2026-0156",
        lines=l, subtotal=s, tax=bad_tax, total=s + bad_tax, tax_mode="inter"), False))

    l = [dict(desc="Printed catalogue, A4, 32 pages (1,000 copies) incl. GST", hsn="4911", qty=1, rate=59000)]
    specs.append(("09_granite_tax_inclusive.pdf", "V006", layout_classic, dict(
        number="GPH-2026-219", date_str="03-12-2026", due_str="18-12-2026", po="PO-2026-0160",
        lines=l, subtotal=59000, tax=0, total=59000, tax_mode="intra", inclusive=True), False))

    for i, (fname, vid, layout, inv, scanned) in enumerate(specs):
        path = OUT / fname
        layout(path, VENDORS[vid], inv)
        if scanned:
            scan(path, seed=100 + i)
        print("wrote", path.relative_to(ROOT))


if __name__ == "__main__":
    build()
