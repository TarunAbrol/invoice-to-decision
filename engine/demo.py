"""Process every sample invoice in one go, so a new workspace has a real history to look at on the dashboard.

Each sample goes through the normal pipeline, in file order (03 before 04, so the second part-bill sees the
first), with the rules reader and OCR only: no AI calls, so no daily limits and no cost. Nothing is simulated.
"""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from .config import INVOICES, Policy
from .pipeline import run

log = logging.getLogger(__name__)


def sample_files() -> list[Path]:
    return sorted(Path(INVOICES).glob("*.pdf"))


def process_samples(db, policy: Policy | None = None, today: date | None = None, on_each=None) -> list[dict]:
    """Run every sample invoice through the pipeline, in order. on_each(i, n, result) is called after each one
    (for a progress bar). A sample that fails is logged and skipped, so one bad read never stops the rest."""
    files = sample_files()
    results = []
    for i, file in enumerate(files, 1):
        try:
            result = run(file.read_bytes(), file.name, policy, db=db, today=today)
        except Exception:
            log.exception("Sample %s failed", file.name)
            continue
        results.append(result)
        if on_each:
            on_each(i, len(files), result)
    return results
