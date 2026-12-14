"""Stage 1: get text out of a PDF.

Clean PDFs have a text layer, so we read it directly (fast, exact).
Scanned PDFs have no text layer, so we render each page to an image and OCR it.
We record which method was used, because a scanned read is less trustworthy
and the decision engine takes that into account. OCR takes seconds per page, so
the last few scans' page images and OCR text are kept in memory for repeat reads.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

MIN_TEXT_CHARS = 40  # below this, treat the page as scanned
SCANS_KEPT = 8       # scans whose page images and OCR text stay in memory
SCAN_CACHE_BYTES = 64 * 1024 * 1024   # and at most this much page-image data (about 1.5 MB per page)

# Windows installers put Tesseract here without always adding it to PATH.
TESSERACT_FALLBACK_PATHS = [Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
                            Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")]


class UnreadableDocument(Exception):
    """The file is not a PDF we can open (corrupt, renamed, or password-protected)."""


def find_tesseract() -> str | None:
    """Path to the Tesseract OCR program, or None if it isn't installed."""
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    return next((str(p) for p in TESSERACT_FALLBACK_PATHS if p.exists()), None)


def ocr_available() -> bool:
    """True when scanned pages can be OCR'd on this machine (pytesseract and the Tesseract program are present)."""
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return find_tesseract() is not None


@dataclass
class ReadResult:
    text: str
    method: str                      # "text-layer" | "ocr" | "none"
    pages: int
    ocr_confidence: float | None = None
    images: list[bytes] = field(default_factory=list)  # PNG bytes per page (scanned only)
    file_hash: str = ""
    notes: list[str] = field(default_factory=list)


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render_pages(pdf_bytes: bytes, dpi: int = 300, max_pages: int | None = None) -> list[bytes]:
    """Render PDF pages to PNG bytes. Prefers pypdfium2 (pip-only), falls back to poppler's pdftoppm."""
    try:
        import pypdfium2 as pdfium  # type: ignore

        pdf = pdfium.PdfDocument(pdf_bytes)
        out = []
        for i in range(min(len(pdf), max_pages or len(pdf))):
            img = pdf[i].render(scale=dpi / 72).to_pil().convert("L")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            out.append(buf.getvalue())
        return out
    except ImportError:
        pass
    if not shutil.which("pdftoppm"):
        raise RuntimeError("Install pypdfium2 (pip) or poppler (pdftoppm) to read scanned PDFs.")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(pdf_bytes)
        subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", str(src), f"{tmp}/p"], check=True)
        return [p.read_bytes() for p in sorted(Path(tmp).glob("p*.png"))][:max_pages]


_render_pages = render_pages  # older name, kept for callers that still use it


def _ocr(png_pages: list[bytes]) -> tuple[str, float | None]:
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return "", None
    exe = find_tesseract()
    if not exe:
        return "", None
    pytesseract.pytesseract.tesseract_cmd = exe
    texts, confs = [], []
    try:
        for png in png_pages:
            img = Image.open(io.BytesIO(png))
            texts.append(pytesseract.image_to_string(img, config="--psm 6"))
            data = pytesseract.image_to_data(img, config="--psm 6", output_type=pytesseract.Output.DICT)
            confs += [float(c) for c, w in zip(data["conf"], data["text"]) if w.strip() and float(c) >= 0]
    except Exception:  # tesseract binary missing or failed: the LLM can still read the page images
        return "", None
    conf = round(sum(confs) / len(confs) / 100, 3) if confs else None
    return "\n".join(texts), conf


_scans: OrderedDict[tuple, tuple] = OrderedDict()
_scans_lock = threading.Lock()


def forget_scans() -> None:
    with _scans_lock:
        _scans.clear()


def _scan_bytes(entry: tuple) -> int:
    return sum(len(png) for png in entry[0])


def scans_kept_bytes() -> int:
    with _scans_lock:
        return sum(_scan_bytes(e) for e in _scans.values())


def _render_and_ocr(file_hash: str, pdf_bytes: bytes) -> tuple[list[bytes], str, float | None]:
    """Page images, OCR text and OCR confidence of a scan. The same scan is often read several times (an AI
    pre-read, compare mode, evaluations), so recent results are reused. The key includes which Tesseract is
    installed, so a server without OCR never gets text it could not have read."""
    key = (file_hash, find_tesseract())
    with _scans_lock:
        hit = _scans.get(key)
        if hit:
            _scans.move_to_end(key)
    if hit is None:
        images = render_pages(pdf_bytes)
        hit = (tuple(images), *_ocr(images))
        with _scans_lock:
            _scans[key] = hit
            # oldest first, until both limits hold (a scan bigger than the whole budget isn't kept at all)
            while _scans and (len(_scans) > SCANS_KEPT
                              or sum(_scan_bytes(e) for e in _scans.values()) > SCAN_CACHE_BYTES):
                _scans.popitem(last=False)
    images, text, conf = hit
    return list(images), text, conf


def read_pdf(pdf_bytes: bytes) -> ReadResult:
    h = file_sha256(pdf_bytes)
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            pages = len(pdf.pages)
            text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    except Exception as e:  # pdfminer raises several types for corrupt, non-PDF or encrypted files
        raise UnreadableDocument("This file couldn't be opened as a PDF. Check it isn't corrupt or "
                                 "password-protected.") from e
    if pages == 0:
        raise UnreadableDocument("This PDF has no pages.")
    if len(text.strip()) >= MIN_TEXT_CHARS:
        return ReadResult(text=text, method="text-layer", pages=pages, file_hash=h)

    # Scanned: render and OCR. Keep the images so an LLM with vision can read them too.
    images, ocr_text, conf = _render_and_ocr(h, pdf_bytes)
    notes = []
    if not ocr_text.strip():
        notes.append("No text layer and OCR unavailable or empty.")
        return ReadResult(text="", method="none", pages=pages, images=images, file_hash=h, notes=notes)
    return ReadResult(text=ocr_text, method="ocr", pages=pages, ocr_confidence=conf,
                      images=images, file_hash=h, notes=notes)
