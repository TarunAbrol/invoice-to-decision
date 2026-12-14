"""Settings for the invoice decision engine. Everything a reviewer might ask to tune lives here."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
INVOICES = ROOT / "invoices"
# Database for command-line runs (run_all.py). The app gives each visitor their own (engine/workspace.py).
DB_PATH = Path(os.environ.get("INVOICE_DB", DATA / "runs.db"))

# The demo company receiving the invoices (the "buyer"). Invoices must be addressed to its GSTIN. An account can
# set its own company instead (engine/company_data.py); every check then uses that one.
BUYER = {
    "name": "Wide World Importers India Pvt Ltd",
    "gstin": "29AAACW4127K1Z3",
    "state_code": "29",  # Karnataka
}


def sign_off(company_name: str = BUYER["name"]) -> str:
    """How emails to vendors are signed."""
    return f"Thanks,\nAccounts Payable, {company_name}"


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
