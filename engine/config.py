"""Settings for the invoice decision engine. Everything a reviewer might ask to tune lives here."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
INVOICES = ROOT / "invoices"
DB_PATH = Path(os.environ.get("INVOICE_DB", DATA / "runs.db"))

# The company receiving the invoices (the "buyer"). Invoices must be addressed to this GSTIN.
BUYER = {
    "name": "Northwind Retail Pvt Ltd",
    "gstin": "29AACCN4821K1Z9",
    "state_code": "29",  # Karnataka
}

GST_RATE = 0.18


@dataclass
class Policy:
    # Over-billing tolerance on a PO: the lower of these two.
    tolerance_pct: float = 1.0        # percent of PO value
    tolerance_abs: float = 1000.0     # rupees
    # Rounding slack for arithmetic checks (paise rounding, per-line rounding).
    rounding_slack: float = 1.0
    # Invoices older than this are sent for review.
    max_invoice_age_days: int = 180
    # PO inference (when the invoice has no PO number).
    infer_min_score: float = 0.80
    infer_min_margin: float = 0.15
    # Possible-duplicate window (same vendor, same total, different number).
    dup_window_days: int = 7
    # Use an LLM for extraction when an API key is present.
    use_llm: bool = field(default_factory=lambda: bool(os.environ.get("ANTHROPIC_API_KEY")))
    llm_model: str = field(default_factory=lambda: os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
