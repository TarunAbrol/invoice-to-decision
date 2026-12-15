"""Normalisers that let the same invoice, PO, date or company written two ways compare equal (SPEC 9.2, 16)."""
import pytest

from engine.extract import norm_invoice_no, norm_po, to_date
from engine.parse import same_company, to_amount


def test_invoice_number_written_two_ways_is_the_same():
    assert norm_invoice_no("LIT-2026-179") == norm_invoice_no("LIT-2026-0179") == norm_invoice_no("lit 2026/179")


def test_po_number_written_three_ways_is_the_same():
    assert norm_po("PO/2026/0015") == norm_po("po 2026-15") == "PO-2026-0015"


@pytest.mark.parametrize("text", ["12/04/2026", "12-04-2026", "12/04/26", "Dec 4, 2026", "December 4 2026",
                                  "4 Dec 2026", "2026-12-04"])
def test_dates_are_month_first_us_style(text):
    assert to_date(text) == "2026-12-04"


@pytest.mark.parametrize("a, b", [("Wide World Importers", "WIDE WORLD IMPORTERS, INC."),
                                  ("Contoso, Ltd.", "Contoso Ltd"), ("Fabrikam, Inc.", "Fabrikam Incorporated"),
                                  ("Acme Corp", "ACME Corporation"), ("The Phone Company", "The Phone Co.")])
def test_the_same_company_written_two_ways_matches(a, b):
    assert same_company(a, b)


@pytest.mark.parametrize("a, b", [("Wide World Importers", "Tailspin Toys"), ("Wide World Importers", ""),
                                  ("Wide World Importers", None), ("Contoso, Ltd.", "Contoso Pharmaceuticals")])
def test_different_companies_do_not_match(a, b):
    assert not same_company(a, b)


@pytest.mark.parametrize("text, value", [("$3,100.00", 3100.0), ("US$12.50", 12.5), ("1,616,370.00", 1616370.0)])
def test_dollar_amounts_read_with_or_without_the_sign(text, value):
    assert to_amount(text) == value
