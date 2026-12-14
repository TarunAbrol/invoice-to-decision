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
