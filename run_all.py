"""Run every demo invoice through the engine from the command line and print the decisions.

    python run_all.py          # fresh database, all invoices in order
"""
import sys
from datetime import date
from pathlib import Path

from engine import store
from engine.config import DB_PATH, INVOICES, Policy
from engine.pipeline import run

import json

# What the rules reader + Tesseract OCR (no AI) should decide for each sample, from the shared fixtures.
EXPECTED = {r["file"][:2]: r["expected_decision_rules_only"]
            for r in json.load(open(Path(__file__).parent / "fixtures" / "expected_results.json"))["results"]}

if __name__ == "__main__":
    store.reset(DB_PATH)
    ok = True
    for pdf in sorted(Path(INVOICES).glob("*.pdf")):
        r = run(pdf.read_bytes(), pdf.name, Policy(), db=DB_PATH, today=date(2026, 12, 12))
        exp = EXPECTED.get(pdf.name[:2])
        mark = "ok " if r["decision"] == exp else "XX "
        ok &= r["decision"] == exp
        print(f"{mark}{pdf.name:38} {r['decision']:8} conf={r['confidence']:.2f}  {r['headline']}")
        for c in r["checks"]:
            if c["action"] or c["outcome"] in ("info", "warn"):
                print(f"      - [{c['outcome']}/{c['action']}] {c['label']}: {c['message']}")
    print("\nALL AS EXPECTED" if ok else "\nSOME DECISIONS DIFFER")
    sys.exit(0 if ok else 1)
