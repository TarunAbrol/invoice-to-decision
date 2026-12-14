"""Stage 1: get text out of a PDF.

Clean PDFs have a text layer, so we read it directly (fast, exact).
Scanned PDFs have no text layer, so we render each page to an image and OCR it.
We record which method was used, because a scanned read is less trustworthy
and the decision engine takes that into account.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

MIN_TEXT_CHARS = 40  # below this, treat the page as scanned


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


def _render_pages(pdf_bytes: bytes, dpi: int = 300) -> list[bytes]:
    """Render PDF pages to PNG bytes. Prefers pypdfium2 (pip-only), falls back to poppler's pdftoppm."""
    try:
        import pypdfium2 as pdfium  # type: ignore

        pdf = pdfium.PdfDocument(pdf_bytes)
        out = []
        for i in range(len(pdf)):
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
        return [p.read_bytes() for p in sorted(Path(tmp).glob("p*.png"))]


def _ocr(png_pages: list[bytes]) -> tuple[str, float | None]:
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return "", None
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


def read_pdf(pdf_bytes: bytes) -> ReadResult:
    h = file_sha256(pdf_bytes)
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        pages = len(pdf.pages)
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    if len(text.strip()) >= MIN_TEXT_CHARS:
        return ReadResult(text=text, method="text-layer", pages=pages, file_hash=h)

    # Scanned: render and OCR. Keep the images so an LLM with vision can read them too.
    images = _render_pages(pdf_bytes)
    ocr_text, conf = _ocr(images)
    notes = []
    if not ocr_text.strip():
        notes.append("No text layer and OCR unavailable or empty.")
        return ReadResult(text="", method="none", pages=pages, images=images, file_hash=h, notes=notes)
    return ReadResult(text=ocr_text, method="ocr", pages=pages, ocr_confidence=conf,
                      images=images, file_hash=h, notes=notes)
