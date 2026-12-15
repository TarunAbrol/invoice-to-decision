"""Loading the demo company into Supabase: the bundled CSVs become typed rows (no database needed to check)."""
from engine import pg_seed


def test_demo_rows_cover_every_bundled_table_in_load_order():
    assert [table for table, _, _ in pg_seed.demo_tables()] == ["vendors", "purchase_orders", "po_lines", "ledger"]


def test_numbers_become_numbers_and_blanks_become_null():
    columns, rows = next((c, r) for t, c, r in pg_seed.demo_tables() if t == "ledger")
    row = dict(zip(columns, rows[0]))
    assert isinstance(row["subtotal"], float) and isinstance(row["total"], float)
    assert isinstance(row["invoice_number"], str) and "source_run" not in row   # the database leaves it NULL
    assert pg_seed._typed("note", "") is None and pg_seed._typed("quantity", "") is None


def test_whole_numbers_stay_whole():
    columns, rows = next((c, r) for t, c, r in pg_seed.demo_tables() if t == "po_lines")
    line = dict(zip(columns, rows[0]))
    assert isinstance(line["line_no"], int) and isinstance(line["quantity"], int)
    assert len(rows) == 8367


def test_guest_cleanup_runs_at_most_once_an_hour(monkeypatch):
    calls = []
    monkeypatch.setattr(pg_seed, "_delete_idle_guests", lambda days: calls.append(days) or 2)
    monkeypatch.setattr(pg_seed, "_last_cleanup", None)
    assert pg_seed.delete_idle_guests(now=1000.0) == 2
    assert pg_seed.delete_idle_guests(now=1000.0 + 3599) == 0          # too soon: nothing asked of the database
    assert pg_seed.delete_idle_guests(now=1000.0 + 3600) == 2
    assert calls == [7, 7]


def test_the_demo_in_the_database_is_current_when_its_suppliers_match_the_bundled_ones():
    bundled = pg_seed.demo_suppliers()
    assert ("V007", "Litware, Inc.", "68-7259410") in bundled and len(bundled) == 13
    assert pg_seed.demo_is_current(bundled)
    assert pg_seed.demo_is_current(list(reversed(bundled)))


def test_an_older_demo_in_the_database_is_out_of_date():
    india = [("V007", "Litware Pvt Ltd", "29AAACL7259R1ZL")] + pg_seed.demo_suppliers()[1:]
    assert not pg_seed.demo_is_current(india)
    assert not pg_seed.demo_is_current([])
