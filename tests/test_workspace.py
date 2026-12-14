"""Per-visitor workspaces: each visitor's runs, ledger and queue live in their own database file."""
import os
import time

import pytest

from engine import store, workspace
from engine.pipeline import run

from conftest import ROOT, TODAY, golden, pdf

INVOICE_01 = "01_litware_clean_po_match.pdf"


@pytest.fixture
def workspaces(tmp_path, monkeypatch):
    folder = tmp_path / "workspaces"
    monkeypatch.setattr(workspace, "WORKSPACES", folder)
    return folder


def process_01(db):
    return run(pdf(INVOICE_01), INVOICE_01, db=db, today=TODAY, fields_override=golden(INVOICE_01))


@pytest.mark.parametrize("bad", ["../../etc", "..\\..\\x", "abcd/123", "ABCD1234", "abcd123", "abcd12345",
                                 "abcd 123", "abcd123\n", "", None, 12345678, "abcd123é"])
def test_workspace_id_rejects_path_tricks(bad, workspaces):
    assert not workspace.valid_id(bad)
    with pytest.raises(ValueError):
        workspace.db_path(bad)


def test_valid_id_maps_to_a_file_inside_the_workspaces_folder(workspaces):
    assert workspace.valid_id("abcd1234")
    assert workspace.db_path("abcd1234") == workspaces / "abcd1234.db"


def test_new_ids_are_valid_and_different():
    ids = {workspace.new_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(workspace.valid_id(i) for i in ids)


def test_two_workspaces_do_not_see_each_others_runs(workspaces):
    mine, theirs = workspace.open_workspace("aaaa1111"), workspace.open_workspace("bbbb2222")
    assert process_01(mine)["decision"] == "APPROVE"
    assert len(store.runs(mine)) == 1 and store.runs(theirs) == []
    assert len(store.ledger(mine)) == len(store.ledger(theirs)) + 1
    # The same invoice in the other workspace is not a duplicate there.
    assert process_01(theirs)["decision"] == "APPROVE"


def test_reset_touches_only_one_workspace(workspaces):
    mine, theirs = workspace.open_workspace("aaaa1111"), workspace.open_workspace("bbbb2222")
    process_01(mine)
    process_01(theirs)
    store.reset(mine)
    assert store.runs(mine) == []
    assert len(store.runs(theirs)) == 1


def test_open_workspace_seeds_on_first_use_and_keeps_data_after(workspaces):
    db = workspace.open_workspace("cccc3333")
    assert len(store.vendors(db)) > 0
    process_01(db)
    assert len(store.runs(workspace.open_workspace("cccc3333"))) == 1


def test_cleanup_removes_workspaces_untouched_for_7_days(workspaces):
    old, recent = workspace.open_workspace("old00000"), workspace.open_workspace("new00000")
    eight_days_ago = time.time() - 8 * 86400
    os.utime(old, (eight_days_ago, eight_days_ago))
    assert workspace.cleanup(max_age_days=7) == 1
    assert not old.exists() and recent.exists()


def test_cleanup_without_a_workspaces_folder_does_nothing(workspaces):
    assert workspace.cleanup() == 0


def test_temp_workspace_is_seeded_and_removed_afterwards(workspaces):
    with workspace.temp_workspace() as db:
        assert len(store.vendors(db)) > 0
        process_01(db)
        assert db.exists()
    assert not db.exists()
    assert not workspaces.exists() or not any(workspaces.iterdir())   # never shows up as a visitor workspace


def test_app_replaces_a_tampered_workspace_id(workspaces):
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    app.query_params["ws"] = "../../secrets"
    app.run()
    assert not app.exception
    new_id = app.query_params["ws"]
    new_id = new_id[0] if isinstance(new_id, list) else new_id
    assert workspace.valid_id(new_id)
    assert (workspaces / f"{new_id}.db").exists()
    assert not (ROOT.parent / "secrets.db").exists()
