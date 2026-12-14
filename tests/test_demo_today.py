"""DEMO_TODAY pins the engine's "today", so the sample invoices don't age out of the date check on a live demo."""
from datetime import date

from engine import settings
from engine.pipeline import run

from conftest import golden, pdf

FILE = "01_litware_clean_po_match.pdf"


def process(db, **kw):
    return run(pdf(FILE), FILE, db=db, fields_override=golden(FILE), **kw)


def date_check(result):
    return next(c for c in result["checks"] if c["id"] == "date")


def test_demo_today_is_the_date_the_rules_use(fresh_db, monkeypatch):
    monkeypatch.setenv("DEMO_TODAY", "2027-09-01")                 # the sample is over 180 days old by then
    assert date_check(process(fresh_db))["action"] == "REVIEW"
    monkeypatch.setenv("DEMO_TODAY", "2026-12-12")
    assert date_check(process(fresh_db))["outcome"] == "pass"


def test_a_date_passed_in_wins_over_demo_today(fresh_db, monkeypatch):
    monkeypatch.setenv("DEMO_TODAY", "2027-09-01")
    assert date_check(process(fresh_db, today=date(2026, 12, 12)))["outcome"] == "pass"


def test_demo_today_is_read_as_an_iso_date_and_ignored_otherwise(monkeypatch):
    assert settings.demo_today() is None
    monkeypatch.setenv("DEMO_TODAY", "2026-12-12")
    assert settings.demo_today() == date(2026, 12, 12)
    monkeypatch.setenv("DEMO_TODAY", "next tuesday")
    assert settings.demo_today() is None
