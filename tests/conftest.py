"""Shared test helpers: the labelled samples, golden fields, a fresh database per test, and the pinned 'today'."""
from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pytest

from engine import reader, store

ROOT = Path(__file__).resolve().parents[1]
INVOICES = ROOT / "invoices"
TODAY = date(2026, 12, 12)  # the scenario date the fixtures were written for

GOLDEN = {g["file"]: g for g in json.loads((ROOT / "fixtures" / "golden_fields.json").read_text())["invoices"]}
EXPECTED = {r["file"]: r for r in json.loads((ROOT / "fixtures" / "expected_results.json").read_text())["results"]}
SAMPLES = sorted(p.name for p in INVOICES.glob("*.pdf"))
TEXT_SAMPLES = [s for s in SAMPLES if not GOLDEN[s]["scanned"]]

requires_tesseract = pytest.mark.skipif(not reader.ocr_available(), reason="Tesseract OCR is not installed")


def golden(file: str) -> dict:
    """The printed values of one sample, in the engine's field-dict shape (PO key renamed, rates as fractions)."""
    f = copy.deepcopy(GOLDEN[file]["fields"])
    f["po_number"] = f.pop("po_number_printed", None)
    for t in f["tax_lines"]:
        t["rate"] = t["rate"] / 100 if t.get("rate") is not None else None
    f["vendor_gstin_repaired"] = False
    f["source"] = "golden"
    return f


def pdf(file: str) -> bytes:
    return (INVOICES / file).read_bytes()


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    """An isolated, freshly seeded database for one test."""
    db = tmp_path / "test.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    store.reset()
    return db
