"""read_with_ai(): the only way the engine talks to an AI model.

Order of work for one invoice: is the model available -> cached read? -> what to send (PDF, page images or
text) -> within today's limit? -> ask the provider -> cache the result. Quota errors are counted so a
model that keeps failing is hidden for the day.
"""
from __future__ import annotations

import io

from PIL import Image

from ..reader import file_sha256, render_pages
from . import cache, catalogue, limits, providers
from .base import AILimitError, AIQuotaError, AIReadError, AIReadResult, choose_input_mode

MAX_PAGES = 2
IMAGE_DPI = 150
MAX_SIDE_PX = 1600


def _fit_png(png: bytes, max_side: int = MAX_SIDE_PX) -> bytes:
    """Shrink a page image so its longest side is at most max_side pixels."""
    image = Image.open(io.BytesIO(png))
    image.thumbnail((max_side, max_side))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def page_images_for_ai(pdf_bytes: bytes, page_images: list[bytes]) -> list[bytes]:
    """Up to the first 2 pages as PNG, longest side at most 1600 px. Reuses OCR renders when there are some."""
    pages = page_images[:MAX_PAGES] or render_pages(pdf_bytes, dpi=IMAGE_DPI, max_pages=MAX_PAGES)
    return [_fit_png(p) for p in pages]


def read_with_ai(model_id: str, pdf_bytes: bytes, page_images: list[bytes], text: str,
                 fresh: bool = False) -> AIReadResult:
    """Read one invoice with one catalogue model. Raises AIReadError (or a subclass) on any failure."""
    spec = catalogue.get_spec(model_id)
    if spec is None or not catalogue.is_available(spec):
        raise AIReadError(f"model '{model_id}' is not available")
    file_hash = file_sha256(pdf_bytes)
    if not fresh:
        hit = cache.get(file_hash, model_id)
        if hit:
            return hit
    mode = choose_input_mode(spec, bool(text.strip()))
    images = page_images_for_ai(pdf_bytes, page_images) if mode == "images" else []
    if not limits.try_consume():
        raise AILimitError("Daily AI limit reached")
    try:
        result = providers.make_reader(spec).read(pdf_bytes, images, text)
    except AIQuotaError:
        limits.record_quota_error(model_id)
        raise
    cache.put(file_hash, result)
    return result
