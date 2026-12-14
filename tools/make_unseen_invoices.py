"""Generate the four "unseen" sample invoices (10-13) in ./invoices.

These test what the rules reader can't handle and an AI reader can:
  10 Orion     new layout: "Document No.", "Central Tax", "Net Payable"    -> AI: APPROVE   (rules reader misses fields)
  11 Sunrise   one bundled lump-sum line; PO only implied ("your order")   -> AI: APPROVE, PO inferred (rules: REVIEW)
  12 Delta     phone photo of a printed invoice: tilted, shadowed, JPEG    -> AI: APPROVE   (OCR may struggle)
  13 Granite   invoice number missing altogether                          -> REVIEW for every reader (the AI must not invent one)

Run:  python tools/make_unseen_invoices.py
Needs: reportlab, pillow, numpy, and poppler (pdftoppm) for the photo.
"""
from __future__ import annotations

import random
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

import make_invoices as mk  # same folder: shared helpers (inr, words, BUYER, VENDORS, layout_classic)

OUT = mk.OUT
BUYER = mk.BUYER
V = dict(mk.VENDORS)
V["V007"] = dict(name="Orion Electricals Pvt Ltd", addr="45 Industrial Suburb, Yeshwanthpur, Bengaluru 560022",
                 gstin="29AAFCO5512M1Z3", bank="Canara Bank, Yeshwanthpur", acct="60234517890012", ifsc="CNRB0001234")
V["V008"] = dict(name="Sunrise Interiors LLP", addr="12 Old Airport Road, Bengaluru 560017",
                 gstin="29ABEFS7781K1ZD", bank="HDFC Bank, Domlur", acct="50200099887766", ifsc="HDFC0002468")
inr = mk.inr


def layout_orion(path, v, inv):
    """Unfamiliar layout: labels the rules reader has never seen."""
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setStrokeColor(colors.HexColor("#C47F00"))
    c.setLineWidth(2)
    c.line(20 * mm, H - 18 * mm, W - 20 * mm, H - 18 * mm)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(20 * mm, H - 28 * mm, v["name"])
    c.setFont("Helvetica", 8.5)
    c.drawString(20 * mm, H - 33 * mm, v["addr"])
    c.drawString(20 * mm, H - 37 * mm, "GSTIN " + v["gstin"])
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(W - 20 * mm, H - 28 * mm, "BILL OF SUPPLY CUM TAX DOCUMENT")
    c.setFont("Helvetica", 9)
    y = H - 50 * mm
    for k, val in [("Document No.", inv["number"]), ("Doc. Date", inv["date_str"]),
                   ("Client Order", inv["po"]), ("Pay before", inv["due_str"])]:
        c.drawString(20 * mm, y, k)
        c.drawString(50 * mm, y, val)
        y -= 5 * mm
    c.drawString(115 * mm, H - 50 * mm, "Consignee / Recipient")
    c.drawString(115 * mm, H - 55 * mm, BUYER["name"])
    c.drawString(115 * mm, H - 60 * mm, "GSTIN " + BUYER["gstin"])
    y = H - 82 * mm
    c.setFont("Helvetica-Bold", 9)
    for x, h in [(20, "Item"), (115, "Nos."), (135, "Price/unit"), (170, "Value")]:
        c.drawString(x * mm, y, h)
    c.setFont("Helvetica", 9)
    y -= 7 * mm
    for ln in inv["lines"]:
        c.drawString(20 * mm, y, ln["desc"])
        c.drawString(115 * mm, y, f"{ln['qty']:g} nos")
        c.drawString(135 * mm, y, "@ " + inr(ln["rate"]))
        c.drawRightString(W - 20 * mm, y, inr(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    y -= 6 * mm
    for k, val in [("Value of supply", inv["subtotal"]), ("Central Tax 9%", inv["tax"] / 2),
                   ("State Tax 9%", inv["tax"] / 2), ("Net Payable", inv["total"])]:
        c.setFont("Helvetica-Bold" if k == "Net Payable" else "Helvetica", 9.5)
        c.drawString(115 * mm, y, k)
        c.drawRightString(W - 20 * mm, y, inr(val))
        y -= 6 * mm
    y -= 8 * mm
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, y, f"Beneficiary: {v['name']}, {v['bank']}, A/c {v['acct']}, IFSC {v['ifsc']}")
    c.save()


def layout_sunrise(path, v, inv):
    """One bundled lump-sum line, and the PO is only referred to, never numbered."""
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    c.setFont("Helvetica-Bold", 16)
    c.drawString(20 * mm, H - 25 * mm, v["name"])
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, H - 31 * mm, v["addr"] + "  |  GSTIN " + v["gstin"])
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, H - 45 * mm, "TAX INVOICE")
    c.setFont("Helvetica", 9.5)
    c.drawString(20 * mm, H - 53 * mm, f"Invoice No: {inv['number']}")
    c.drawString(20 * mm, H - 58 * mm, f"Invoice Date: {inv['date_str']}")
    c.drawString(20 * mm, H - 63 * mm, f"Due Date: {inv['due_str']}")
    c.drawString(115 * mm, H - 53 * mm, "To: " + BUYER["name"])
    c.drawString(115 * mm, H - 58 * mm, "GSTIN: " + BUYER["gstin"])
    c.drawString(20 * mm, H - 73 * mm, inv["reference"])
    y = H - 88 * mm
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(20 * mm, y, "Description of work")
    c.drawRightString(W - 20 * mm, y, "Amount (Rs)")
    c.line(20 * mm, y - 2 * mm, W - 20 * mm, y - 2 * mm)
    c.setFont("Helvetica", 9.5)
    y -= 8 * mm
    for ln in inv["lines"]:
        c.drawString(20 * mm, y, ln["desc"])
        c.drawRightString(W - 20 * mm, y, inr(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    y -= 6 * mm
    for k, val in [("Sub Total", inv["subtotal"]), ("CGST @ 9%", inv["tax"] / 2), ("SGST @ 9%", inv["tax"] / 2),
                   ("Total", inv["total"])]:
        c.setFont("Helvetica-Bold" if k == "Total" else "Helvetica", 9.5)
        c.drawString(115 * mm, y, k)
        c.drawRightString(W - 20 * mm, y, inr(val))
        y -= 6 * mm
    y -= 8 * mm
    c.drawString(20 * mm, y, f"Bank: {v['bank']}  A/c No: {v['acct']}  IFSC: {v['ifsc']}")
    c.save()


def phone_photo(pdf_path: Path, seed: int):
    """Turn a clean PDF into a 'phone photo': perspective tilt, rotation, uneven light, blur, JPEG."""
    rnd = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", "130", "-png", "-f", "1", "-l", "1", str(pdf_path), f"{tmp}/p"], check=True)
        im = Image.open(sorted(Path(tmp).glob("p*.png"))[0]).convert("RGB")
    w, h = im.size
    pad = 60
    canvas_im = Image.new("RGB", (w + 2 * pad, h + 2 * pad), (92, 84, 74))  # desk behind the paper
    canvas_im.paste(im, (pad, pad))
    W2, H2 = canvas_im.size
    # perspective: top edge narrower than bottom, as if shot from slightly below
    quad = (35, 10, 5, H2 - 25, W2 - 5, H2 - 5, W2 - 20, 45)  # source corners: upper-left, lower-left, lower-right, upper-right
    im = canvas_im.transform((W2, H2), Image.QUAD, quad, resample=Image.BICUBIC)
    im = im.rotate(rnd.uniform(2.0, 3.0), expand=False, fillcolor=(92, 84, 74), resample=Image.BICUBIC)
    # uneven lighting: darker towards one corner
    shade = Image.new("L", im.size, 0)
    d = ImageDraw.Draw(shade)
    for i in range(0, W2, 8):
        d.rectangle([i, 0, i + 8, H2], fill=int(55 * i / W2))
    arr = np.asarray(im).astype(np.int16) - np.asarray(shade)[..., None]
    arr = arr + np.random.default_rng(seed).normal(0, 6, arr.shape)
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7))
    with tempfile.TemporaryDirectory() as tmp:
        jpg = Path(tmp) / "photo.jpg"
        im.save(jpg, "JPEG", quality=62)
        Image.open(jpg).convert("RGB").save(pdf_path, "PDF", resolution=130)


def build():
    specs = []
    l = [dict(desc="LED panel light 2x2 ft, 36W", qty=40, rate=1800), dict(desc="Installation charges", qty=1, rate=12000)]
    s, t, tot = mk.money(l)
    specs.append(("10_orion_new_layout.pdf", "V007", layout_orion, dict(
        number="OE/DN/2026-27/0193", date_str="09-12-2026", due_str="08-01-2027", po="PO-2026-0175",
        lines=l, subtotal=s, tax=t, total=tot), None))

    l = [dict(desc="Supply and installation of glass partitions (lump sum as per quote)", qty=1, rate=240000)]
    s, t, tot = mk.money(l)
    specs.append(("11_sunrise_bundled_implied_po.pdf", "V008", layout_sunrise, dict(
        number="SI-2026-0412", date_str="08-12-2026", due_str="07-01-2027",
        reference="Work completed against your purchase order dated 02-12-2026 for the 3rd floor office.",
        lines=l, subtotal=s, tax=t, total=tot), None))

    l = [dict(desc="A4 copier paper, 500 sheets", hsn="4802", qty=100, rate=300),
         dict(desc="Ball pens, box of 50", hsn="9608", qty=50, rate=400),
         dict(desc="Files and folders (assorted)", hsn="4820", qty=1, rate=11000)]
    s, t, tot = mk.money(l)
    specs.append(("12_delta_phone_photo.pdf", "V004", mk.layout_classic, dict(
        number="DOS/2026/0901", date_str="11-12-2026", due_str="26-12-2026", po="PO-2026-0171",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="inter"), "photo"))

    l = [dict(desc="Letterhead A4 100gsm (2,000)", hsn="4911", qty=2000, rate=10),
         dict(desc="Envelopes DL (2,000)", hsn="4817", qty=2000, rate=5)]
    s, t, tot = mk.money(l)
    specs.append(("13_granite_missing_number.pdf", "V006", mk.layout_classic, dict(
        number=None, date_str="10-12-2026", due_str="25-12-2026", po="PO-2026-0182",
        lines=l, subtotal=s, tax=t, total=tot, tax_mode="intra"), None))

    for i, (fname, vid, layout, inv, effect) in enumerate(specs):
        path = OUT / fname
        layout(path, V[vid], inv)
        if effect == "photo":
            phone_photo(path, seed=300 + i)
        print("wrote", path.name)
    return specs


if __name__ == "__main__":
    build()
