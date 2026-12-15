"""Stage 1 (reading the PDF): OCR discovery and unreadable files."""
from pathlib import Path

import pytest

from engine import reader

from conftest import pdf, requires_tesseract


def test_tesseract_found_in_windows_default_folder(monkeypatch, tmp_path):
    # Windows installers put tesseract.exe in Program Files without adding it to PATH.
    exe = tmp_path / "tesseract.exe"
    exe.write_text("")
    monkeypatch.setattr(reader.shutil, "which", lambda name: None)
    monkeypatch.setattr(reader, "TESSERACT_FALLBACK_PATHS", [Path(tmp_path / "missing.exe"), exe])
    assert reader.find_tesseract() == str(exe)


def test_tesseract_missing_everywhere(monkeypatch, tmp_path):
    monkeypatch.setattr(reader.shutil, "which", lambda name: None)
    monkeypatch.setattr(reader, "TESSERACT_FALLBACK_PATHS", [tmp_path / "missing.exe"])
    assert reader.find_tesseract() is None


def test_read_pdf_rejects_garbage():
    # A clerk may upload a renamed Word file or a broken download: say so plainly, don't crash.
    with pytest.raises(reader.UnreadableDocument):
        reader.read_pdf(b"this is not a pdf at all")


SCAN = "05_litware_scanned_duplicate.pdf"


@requires_tesseract
def test_a_scan_is_ocred_once_and_each_read_gets_its_own_page_list(monkeypatch):
    calls = []
    real_ocr = reader._ocr
    monkeypatch.setattr(reader, "_ocr", lambda pages: calls.append(len(pages)) or real_ocr(pages))
    reader.forget_scans()
    first, second = reader.read_pdf(pdf(SCAN)), reader.read_pdf(pdf(SCAN))
    assert len(calls) == 1                                   # OCR is the slow step: seconds per page
    assert (first.text, first.ocr_confidence, first.images) == (second.text, second.ocr_confidence, second.images)
    assert first.images is not second.images


@requires_tesseract
def test_a_remembered_scan_is_not_used_once_tesseract_is_gone(monkeypatch):
    assert reader.read_pdf(pdf(SCAN)).method == "ocr"
    monkeypatch.setattr(reader, "find_tesseract", lambda: None)
    again = reader.read_pdf(pdf(SCAN))
    assert again.method == "none" and again.images             # page images are still there for an AI reader


def test_remembered_scans_stay_within_a_memory_budget(monkeypatch):
    calls = []
    real_ocr = reader._ocr
    monkeypatch.setattr(reader, "_ocr", lambda pages: calls.append(len(pages)) or real_ocr(pages))
    one_page = len(reader.render_pages(pdf(SCAN))[0])
    monkeypatch.setattr(reader, "SCAN_CACHE_BYTES", one_page - 1)      # a budget smaller than this scan
    reader.forget_scans()
    reader.read_pdf(pdf(SCAN)), reader.read_pdf(pdf(SCAN))
    assert len(calls) == 2                                          # too big to keep: read again, not kept
    assert reader.scans_kept_bytes() == 0


def _letter_and_scan() -> bytes:
    """Two pages: a typed cover letter (a text layer) and a scanned page (only an image, no text layer)."""
    import io

    from PIL import Image, ImageDraw
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    page = Image.new("L", (600, 200), 255)
    ImageDraw.Draw(page).text((20, 80), "TAX INVOICE  No 77", fill=0)
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4)
    c.drawString(72, 760, "Dear Accounts Payable team, please find our invoice attached. Kind regards.")
    c.showPage()
    c.drawImage(ImageReader(page), 72, 150, width=450, height=600)   # a full-page scan
    c.showPage()
    c.save()
    return out.getvalue()


def test_a_mixed_pdf_reads_text_pages_directly_and_ocrs_only_the_scanned_ones(monkeypatch):
    # A vendor's cover letter is typed, the invoice behind it is a scan: reading only the letter would miss the invoice.
    seen = []
    monkeypatch.setattr(reader, "_ocr", lambda pages: seen.append(len(pages)) or (["SCANNED TEXT"] * len(pages), 0.88))
    reader.forget_scans()
    rd = reader.read_pdf(_letter_and_scan())
    assert seen == [1]                                        # only page 2 goes through OCR
    assert (rd.method, rd.scanned_pages, rd.pages, rd.ocr_confidence) == ("mixed", [2], 2, 0.88)
    assert rd.text.index("Dear Accounts Payable") < rd.text.index("SCANNED TEXT")   # page order kept
    assert len(rd.images) == 2                                # an AI reader sees the whole document


def test_a_mixed_pdf_without_ocr_still_reads_its_text_pages(monkeypatch):
    # No Tesseract on the server: the typed page is still read, and the scanned page is left to an AI reader.
    monkeypatch.setattr(reader, "_ocr", lambda pages: ([], None))
    reader.forget_scans()
    rd = reader.read_pdf(_letter_and_scan())
    assert (rd.method, rd.scanned_pages) == ("mixed", [2])
    assert "Dear Accounts Payable" in rd.text and len(rd.images) == 2
    assert any("page 2" in n for n in rd.notes)


def test_a_text_pdf_and_a_scan_read_as_before():
    assert reader.read_pdf(pdf("01_litware_clean_po_match.pdf")).method == "text-layer"
    assert reader.read_pdf(pdf("01_litware_clean_po_match.pdf")).scanned_pages == []


def test_a_nearly_blank_typed_page_is_not_treated_as_a_scan(monkeypatch):
    # A clean invoice with a short last page ("Thank you") must keep its exact, text-layer read.
    import io

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4)
    c.drawString(72, 760, "TAX INVOICE No ABC/2026/0001, total Rs 1,18,000 payable within 30 days.")
    c.showPage()
    c.drawString(72, 760, "Thank you.")
    c.showPage()
    c.save()
    monkeypatch.setattr(reader, "_ocr", lambda pages: pytest.fail("a typed page was sent to OCR"))
    rd = reader.read_pdf(out.getvalue())
    assert (rd.method, rd.scanned_pages) == ("text-layer", [])


def test_the_read_stage_says_which_pages_were_scanned(monkeypatch, fresh_db):
    from engine import pipeline

    monkeypatch.setattr(reader, "_ocr", lambda pages: (["SCANNED TEXT"] * len(pages), 0.88))
    reader.forget_scans()
    r = pipeline.run(_letter_and_scan(), "letter.pdf", db=fresh_db)
    assert r["stages"][0]["summary"].startswith(
        "Mixed PDF: page 1 from its text layer, page 2 scanned and read with OCR, OCR confidence 88%.")
    assert r["stages"][0]["detail"]["scanned_pages"] == [2]


def test_a_mixed_pdf_whose_scanned_page_cannot_be_read_says_so(monkeypatch, fresh_db):
    # No OCR and no AI reader: the typed page alone can't settle the invoice, and the person must know why.
    from engine import pipeline

    monkeypatch.setattr(reader, "_ocr", lambda pages: ([], None))
    reader.forget_scans()
    r = pipeline.run(_letter_and_scan(), "letter.pdf", db=fresh_db)
    read = next(c for c in r["checks"] if c["id"] == "read")
    assert read["action"] == "REVIEW" and read["message"].startswith("Page 2 is scanned and could not be read")
