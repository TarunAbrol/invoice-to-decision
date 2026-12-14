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


AI_SETTINGS = ["ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY",
               "AI_DEFAULT_MODEL", "AI_DAILY_LIMIT", "SHOW_UNTESTED", "UPLOAD_PASSCODE", "DEMO_TODAY"]


@pytest.fixture(autouse=True)
def hermetic(request, tmp_path, monkeypatch):
    """Every test runs with no API keys, no Streamlit secrets and its own shared database (cache, limits, evals).
    Live provider tests (tests/live) keep the real keys."""
    from engine import settings, shared

    monkeypatch.setattr(shared, "SHARED_DB", tmp_path / "shared.db")
    if "live" in Path(str(request.node.fspath)).parts:
        return
    for name in AI_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "_from_streamlit_secrets", lambda name: None)


def fake_spec(**overrides):
    """A catalogue entry for the fake test reader."""
    from engine.ai.base import ModelSpec

    values = dict(id="fake", label="Fake reader", family="Claude", provider="fake", model="fake-1", api_key_env="",
                  pdf_input=True, image_input=True, input_price_per_mtok=0.10, output_price_per_mtok=0.50,
                  prices_checked="2026-12-14", enabled=True, verified=True, passed_eval="2026-12-14")
    values.update(overrides)
    return ModelSpec(**values)


@pytest.fixture
def fake_model(monkeypatch):
    """Register the fake reader as the only model. Returns a dict to configure it: set 'fields_by_file',
    'replies' or 'error' before running. 'readers' collects every FakeProvider created (to count calls)."""
    from engine.ai import catalogue, providers
    from engine.ai.providers.fake import FakeProvider
    from engine.reader import file_sha256

    setup = {"spec": fake_spec(), "fields_by_file": {f: golden(f) for f in SAMPLES}, "replies": None,
             "error": None, "readers": []}

    def make(spec):
        by_hash = {file_sha256(pdf(f)): fields for f, fields in setup["fields_by_file"].items()}
        reader = FakeProvider(spec, by_hash=by_hash, replies=setup["replies"], error=setup["error"])
        setup["readers"].append(reader)
        return reader

    monkeypatch.setattr(catalogue, "load_catalogue", lambda path=None: [setup["spec"]])
    monkeypatch.setitem(providers.PROVIDER_CLASSES, "fake", make)
    return setup
