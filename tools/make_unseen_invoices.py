"""The four "unseen" sample invoices (10-13): layouts and situations the rules reader was not written for.

  10 Contoso           new layout: "Document No.", "State levy", "Net Payable"    -> AI: APPROVE (rules reader misses fields)
  11 The Phone Company one bundled lump-sum line; PO only implied ("your order")  -> AI: APPROVE, PO inferred (rules: REVIEW)
  12 Graphic Design    phone photo of a printed invoice: tilted, shadowed, JPEG   -> AI: APPROVE (OCR may struggle)
  13 A Datum           invoice number missing altogether                         -> REVIEW for every reader (no invented number)

Run:  python tools/make_invoices.py   (writes all 14 samples and fixtures/golden_fields.json)
"""
from __future__ import annotations

import random
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # run as a script: make the tools package importable
    sys.path.insert(0, str(ROOT))

from tools import make_invoices as mk  # noqa: E402  shared helpers: vendor, po_lines, invoice, amt, layouts

BUYER = mk.BUYER
amt, mdy = mk.amt, mk.mdy


def layout_orion(path, v, inv):
    """Unfamiliar layout: labels the rules reader has never seen."""
    c = canvas.Canvas(str(path), pagesize=LETTER)
    W, H = LETTER
    c.setStrokeColor(colors.HexColor("#C47F00"))
    c.setLineWidth(2)
    c.line(20 * mm, H - 18 * mm, W - 20 * mm, H - 18 * mm)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(20 * mm, H - 28 * mm, v["name"])
    c.setFont("Helvetica", 8.5)
    c.drawString(20 * mm, H - 33 * mm, v["addr"])
    c.drawString(20 * mm, H - 37 * mm, "FEIN " + v["ein"])
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(W - 20 * mm, H - 28 * mm, "STATEMENT OF CHARGES")
    c.setFont("Helvetica", 9)
    y = H - 50 * mm
    for k, val in [("Document No.", inv["number"]), ("Doc. Date", mdy(inv["date"])),
                   ("Client Order", inv["po"]), ("Pay before", mdy(inv["due"]))]:
        c.drawString(20 * mm, y, k)
        c.drawString(50 * mm, y, val)
        y -= 5 * mm
    c.drawString(115 * mm, H - 50 * mm, "Consignee / Recipient")
    c.drawString(115 * mm, H - 55 * mm, BUYER["name"])
    c.drawString(115 * mm, H - 60 * mm, BUYER["addr"].split(", ", 1)[0])
    y = H - 82 * mm
    c.setFont("Helvetica-Bold", 9)
    for x, h in [(20, "Item"), (115, "Nos."), (135, "Price/unit"), (170, "Value")]:
        c.drawString(x * mm, y, h)
    c.setFont("Helvetica", 9)
    y -= 7 * mm
    for ln in inv["lines"]:
        mk.fit(c, ln["desc"], 20 * mm, y, 92 * mm)
        c.drawString(115 * mm, y, f"{ln['qty']:g} nos")
        c.drawString(135 * mm, y, "@ " + amt(ln["rate"]))
        c.drawRightString(W - 20 * mm, y, amt(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    y -= 6 * mm
    for k, val in [("Value of goods", inv["subtotal"]), ("State levy 15%", inv["tax"]),
                   ("Net Payable", inv["total"])]:
        c.setFont("Helvetica-Bold" if k == "Net Payable" else "Helvetica", 9.5)
        c.drawString(115 * mm, y, k)
        c.drawRightString(W - 20 * mm, y, amt(val))
        y -= 6 * mm
    y -= 8 * mm
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, y, f"Beneficiary: {v['name']}, {v['bank']}, A/c {v['acct']}, ABA {v['routing']}")
    c.save()


def layout_sunrise(path, v, inv):
    """One bundled lump-sum line, and the PO is only referred to, never numbered."""
    c = canvas.Canvas(str(path), pagesize=LETTER)
    W, H = LETTER
    c.setFont("Helvetica-Bold", 16)
    c.drawString(20 * mm, H - 25 * mm, v["name"])
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, H - 31 * mm, v["addr"] + "  |  EIN " + v["ein"])
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, H - 45 * mm, "INVOICE")
    c.setFont("Helvetica", 9.5)
    c.drawString(20 * mm, H - 53 * mm, f"Invoice No: {inv['number']}")
    c.drawString(20 * mm, H - 58 * mm, f"Invoice Date: {mdy(inv['date'])}")
    c.drawString(20 * mm, H - 63 * mm, f"Due Date: {mdy(inv['due'])}")
    c.drawString(115 * mm, H - 53 * mm, "To: " + BUYER["name"])
    c.drawString(115 * mm, H - 58 * mm, BUYER["addr"].split(", ", 1)[0])
    c.drawString(20 * mm, H - 73 * mm, inv["reference"])
    y = H - 88 * mm
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(20 * mm, y, "Description")
    c.drawRightString(W - 20 * mm, y, "Amount (USD)")
    c.line(20 * mm, y - 2 * mm, W - 20 * mm, y - 2 * mm)
    c.setFont("Helvetica", 9.5)
    y -= 8 * mm
    for ln in inv["lines"]:
        mk.fit(c, ln["desc"], 20 * mm, y, 130 * mm, size=9.5)
        c.drawRightString(W - 20 * mm, y, amt(ln["qty"] * ln["rate"]))
        y -= 6 * mm
    y -= 6 * mm
    for k, val in [("Sub Total", inv["subtotal"]), ("Sales Tax @ 15%", inv["tax"]), ("Total", inv["total"])]:
        c.setFont("Helvetica-Bold" if k == "Total" else "Helvetica", 9.5)
        c.drawString(115 * mm, y, k)
        c.drawRightString(W - 20 * mm, y, amt(val))
        y -= 6 * mm
    y -= 8 * mm
    c.drawString(20 * mm, y, f"Bank: {v['bank']}  Account No: {v['acct']}  Routing No: {v['routing']}")
    c.save()


def phone_photo(pdf_path: Path, seed: int):
    """Turn a clean PDF into a 'phone photo': perspective tilt, rotation, uneven light, blur, JPEG."""
    rnd = random.Random(seed)
    im = mk.render(pdf_path, 130)[0].convert("RGB")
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


def specs() -> list[tuple]:
    """(file, vendor, layout, invoice, effect) for samples 10-13."""
    con, tpc, gdi, adc = (mk.vendor(i) for i in ("V002", "V012", "V005", "V001"))
    out = [("10_contoso_new_layout.pdf", con, layout_orion,
            mk.invoice(con, "CON-DN-2026-0001", "2026-12-09", "PO-2026-0001", mk.po_lines("PO-2026-0001")), None)]

    # PO-2026-0030 (101 donut and 97 fortune-cookie drives at $12), billed as one lump sum.
    bundled = [{"desc": "USB food flash drives - donut and fortune cookie (lump sum as per quote)", "qty": 1,
                "rate": mk.po_value("PO-2026-0030")}]
    out.append(("11_phone_company_bundled_implied_po.pdf", tpc, layout_sunrise,
                mk.invoice(tpc, "TPC-2026-0001", "2026-12-08", None, bundled,
                           reference="Supplied against your purchase order dated 12/02/2026 for the San Francisco "
                                     "store."),
                None))

    out.append(("12_graphic_design_phone_photo.pdf", gdi, mk.layout_classic,
                mk.invoice(gdi, "GRD-2026-0088", "2026-12-11", "PO-2026-0013", mk.po_lines("PO-2026-0013")),
                "photo"))

    out.append(("13_adatum_missing_number.pdf", adc, mk.layout_classic,
                mk.invoice(adc, None, "2026-12-10", "PO-2026-1828", mk.po_lines("PO-2026-1828")), None))
    return out


if __name__ == "__main__":
    mk.write_all()
