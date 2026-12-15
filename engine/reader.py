"""Stage 1: get text out of a PDF.

Clean PDFs have a text layer, so we read it directly (fast, exact).
Scanned PDFs have no text layer, so we render each page to an image and OCR it.
Some PDFs are both: a typed cover letter in front of a scanned invoice. Each page is
read the right way, so the scan behind the letter is not missed.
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

MIN_TEXT_CHARS = 40  # below this, treat the document (or, next to typed pages, a page) as scanned
MIN_SCAN_AREA = 0.25  # a page counts as scanned only if a picture covers at least this share of it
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
    method: str                      # "text-layer" | "ocr" | "mixed" (some pages each way) | "none"
    pages: int
    ocr_confidence: float | None = None
    images: list[bytes] = field(default_factory=list)  # PNG bytes per page (scanned only)
    file_hash: str = ""
    notes: list[str] = field(default_factory=list)
    scanned_pages: list[int] = field(default_factory=list)   # 1-based numbers of the pages read with OCR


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


def _ocr(png_pages: list[bytes]) -> tuple[list[str], float | None]:
    """The OCR text of each page, and the average word confidence. ([], None) when OCR can't run."""
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return [], None
    exe = find_tesseract()
    if not exe:
        return [], None
    pytesseract.pytesseract.tesseract_cmd = exe
    texts, confs = [], []
    try:
        for png in png_pages:
            img = Image.open(io.BytesIO(png))
            texts.append(pytesseract.image_to_string(img, config="--psm 6"))
            data = pytesseract.image_to_data(img, config="--psm 6", output_type=pytesseract.Output.DICT)
            confs += [float(c) for c, w in zip(data["conf"], data["text"]) if w.strip() and float(c) >= 0]
    except Exception:  # tesseract binary missing or failed: the LLM can still read the page images
        return [], None
    conf = round(sum(confs) / len(confs) / 100, 3) if confs else None
    return texts, conf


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


def _render_and_ocr(file_hash: str, pdf_bytes: bytes,
                    scanned: tuple[int, ...]) -> tuple[list[bytes], list[str], float | None]:
    """Every page's image, the OCR text of the scanned pages (1-based numbers) and the OCR confidence. The same
    scan is often read several times (an AI pre-read, compare mode, evaluations), so recent results are reused.
    The key includes which Tesseract is installed, so a server without OCR never gets text it could not have
    read."""
    key = (file_hash, find_tesseract(), scanned)
    with _scans_lock:
        hit = _scans.get(key)
        if hit:
            _scans.move_to_end(key)
    if hit is None:
        images = render_pages(pdf_bytes)
        texts, conf = _ocr([images[n - 1] for n in scanned])
        hit = (tuple(images), tuple(texts), conf)
        with _scans_lock:
            _scans[key] = hit
            # oldest first, until both limits hold (a scan bigger than the whole budget isn't kept at all)
            while _scans and (len(_scans) > SCANS_KEPT
                              or sum(_scan_bytes(e) for e in _scans.values()) > SCAN_CACHE_BYTES):
                _scans.popitem(last=False)
    images, texts, conf = hit
    return list(images), list(texts), conf


def _picture_share(page) -> float:
    """How much of the page its pictures cover (0 to 1, more when pictures overlap)."""
    area = float(page.width * page.height) or 1.0
    return sum(abs((i["x1"] - i["x0"]) * (i["bottom"] - i["top"])) for i in page.images) / area


def page_list(numbers: list[int]) -> str:
    """[2] -> 'page 2'; [1, 3, 4] -> 'pages 1, 3 and 4'."""
    if len(numbers) == 1:
        return f"page {numbers[0]}"
    return "pages " + ", ".join(map(str, numbers[:-1])) + f" and {numbers[-1]}"


def read_pdf(pdf_bytes: bytes) -> ReadResult:
    h = file_sha256(pdf_bytes)
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            page_texts = [p.extract_text() or "" for p in pdf.pages]
            # with almost no text in the whole file, every page is a scan (photos and scans often have tiny
            # pictures or stamps, so the picture test below only applies next to typed pages)
            if len("".join(page_texts).strip()) < MIN_TEXT_CHARS:
                scanned = list(range(1, len(page_texts) + 1))
            else:
                # a page with no real text but a large picture is a scan behind typed pages, e.g. after a
                # cover letter; a nearly blank typed page (no big picture) has nothing more to read
                scanned = [n for n, (page, text) in enumerate(zip(pdf.pages, page_texts), start=1)
                           if len(text.strip()) < MIN_TEXT_CHARS and _picture_share(page) >= MIN_SCAN_AREA]
    except Exception as e:  # pdfminer raises several types for corrupt, non-PDF or encrypted files
        raise UnreadableDocument("This file couldn't be opened as a PDF. Check it isn't corrupt or "
                                 "password-protected.") from e
    pages = len(page_texts)
    if pages == 0:
        raise UnreadableDocument("This PDF has no pages.")
    if not scanned:
        return ReadResult(text="\n".join(page_texts), method="text-layer", pages=pages, file_hash=h)

    # Render every page (an LLM with vision then sees the whole document) and OCR the scanned ones.
    images, ocr_texts, conf = _render_and_ocr(h, pdf_bytes, tuple(scanned))
    for n, text in zip(scanned, ocr_texts):
        page_texts[n - 1] = text
    text = "\n".join(page_texts)
    found = any(t.strip() for t in ocr_texts)
    notes = []
    if len(scanned) == pages:
        if not found:
            notes.append("No text layer and OCR unavailable or empty.")
            return ReadResult(text="", method="none", pages=pages, images=images, file_hash=h, notes=notes,
                              scanned_pages=scanned)
        return ReadResult(text=text, method="ocr", pages=pages, ocr_confidence=conf, images=images, file_hash=h,
                          notes=notes, scanned_pages=scanned)
    if not found:
        notes.append(f"No text layer on {page_list(scanned)}, and OCR is unavailable or found no text.")
    return ReadResult(text=text, method="mixed", pages=pages, ocr_confidence=conf if found else None,
                      images=images, file_hash=h, notes=notes, scanned_pages=scanned)
