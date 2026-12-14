"""Per-visitor workspaces: one SQLite file each, so people sharing the public link never see each other's runs.

A workspace id is 8 lowercase letters or digits. It travels in the page URL (?ws=...), so anything that
doesn't match exactly is refused before it can become part of a file path. The database is created and
seeded from data/*.csv on first use. What is global (AI cache, daily usage, evaluation history) lives in
data/shared.db instead (see shared.py).
"""
from __future__ import annotations

import re
import secrets
import string
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import store
from .config import DATA

WORKSPACES = DATA / "workspaces"
ID_PATTERN = re.compile(r"[a-z0-9]{8}")
ID_ALPHABET = string.ascii_lowercase + string.digits


def valid_id(ws_id) -> bool:
    """True only for exactly 8 lowercase letters/digits: no slashes, dots or anything else a path could abuse."""
    return isinstance(ws_id, str) and ID_PATTERN.fullmatch(ws_id) is not None


def new_id() -> str:
    """A random workspace id (36^8 ≈ 2.8 trillion possibilities, so ids can't be guessed)."""
    return "".join(secrets.choice(ID_ALPHABET) for _ in range(8))


def db_path(ws_id) -> Path:
    if not valid_id(ws_id):
        raise ValueError("Not a workspace id: expected 8 lowercase letters or digits.")
    return WORKSPACES / f"{ws_id}.db"


def open_workspace(ws_id) -> Path:
    """The workspace's database, created and seeded on first use. Opening it counts as using it."""
    path = db_path(ws_id)
    store.ensure(path)
    path.touch()
    return path


def cleanup(max_age_days: int = 7) -> int:
    """Delete workspaces nobody has used for max_age_days. Returns how many were removed."""
    if not WORKSPACES.exists():
        return 0
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for path in WORKSPACES.glob("*.db"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:  # in use right now, or already gone: leave it for the next cleanup
            continue
    return removed


@contextmanager
def temp_workspace():
    """A freshly seeded throwaway database (for compare mode and the evaluation), deleted afterwards.

    It lives in the system temp folder, outside data/workspaces, so it can never be opened through ?ws=.
    """
    with tempfile.TemporaryDirectory(prefix="invoice-ws-", ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "workspace.db"
        store.reset(path)
        yield path
