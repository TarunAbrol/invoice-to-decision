"""Stage 1 (reading the PDF): OCR discovery and unreadable files."""
from pathlib import Path

import pytest

from engine import reader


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
