# Invoice to Decision

An accounts-payable process that takes a vendor invoice PDF and returns a reasoned decision (**Approve**, **Needs review**, **Hold** or **Reject**), with every stage visible in a live run view, a dashboard of all runs, and a full audit trail.


```
PDF ─► Read ─► Extract ─► Validate ─► Vendor & bank ─► Duplicates ─► Match PO ─► Decide
       text     rules +     maths,      master data,     AP ledger     explicit or    reasons,
       or OCR   LLM, cross- GST, GSTIN, approval,                      inferred PO,   next action,
                checked     dates       bank details                   PO balance     vendor email
```

## Run it locally

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py                 # opens http://localhost:8501
```

Optional, but recommended:

- **LLM reader.** Set `ANTHROPIC_API_KEY` (and optionally `ANTHROPIC_MODEL`, default `claude-sonnet-5-5`). Without a key the app runs on the rules reader alone.
  - macOS/Linux: `export ANTHROPIC_API_KEY=...`
  - Windows PowerShell: `$env:ANTHROPIC_API_KEY="..."`
- **OCR for scanned PDFs.** Install Tesseract.
  - macOS: `brew install tesseract`
  - Ubuntu: `sudo apt install tesseract-ocr`
  - Windows: install the UB Mannheim build and add it to PATH.
  - Without Tesseract, scanned invoices still work when the LLM reader is on, because the model reads the page image.

Check the engine from the command line (fresh database, all 13 demo invoices, expected decisions):

```bash
python run_all.py
```

Measure a reader's accuracy on the 13 labelled samples (decisions, false approvals, 15 fields, time and cost);
the same numbers appear on the Accuracy tab:

```bash
python -m engine.evaluate --reader none           # rules + OCR only
python -m engine.evaluate --reader claude-haiku   # any model id from config/models.toml whose key is set
```

## Put it online (Streamlit Community Cloud, free)

1. Push this folder to a public GitHub repo.
2. On share.streamlit.io, choose **New app**, pick the repo, and set the main file to `app.py`.
3. Under **Advanced settings → Secrets**, add `ANTHROPIC_API_KEY = "..."`.
4. `packages.txt` installs Tesseract on the server automatically.

## Demo invoices

| # | File | What it tests | Expected |
|---|------|---------------|----------|
| 01 | apex_clean_po_match | Clean PDF, explicit PO, exact amount | Approve |
| 02 | cobalt_services_multiline | Services layout, IGST, PO printed as `PO/2026/0155` | Approve |
| 03 | brightline_partial_bill | Part-bill on a PO that is already 60% billed | Approve (Rs 40,000 left) |
| 04 | brightline_over_billing | Next part-bill overshoots the PO | Needs review (3 options offered) |
| 05 | apex_scanned_duplicate | Scanned re-send of a paid invoice, number written `APX/42` vs `APX-0042` | Reject (duplicate) |
| 06 | delta_scanned_no_po | Scanned, OCR misreads GSTIN, no PO, two open POs | Approve (PO inferred, medium confidence) |
| 07 | evergreen_bank_changed | Bank account differs from vendor master; invoice announces "new bank details" | Hold (fraud check) |
| 08 | cobalt_tax_error | GST is Rs 23,600; 18% of Rs 1,20,000 is Rs 21,600 | Reject (vendor email drafted) |
| 09 | granite_tax_inclusive | GST hidden inside one inclusive total | Approve (tax back-calculated) |

Before a demo, press **Reset demo data** in the sidebar. Approvals post to the ledger, so re-running an approved invoice is correctly caught as a duplicate, and run order matters for invoices 03 and 04.

To regenerate the PDFs: `python tools/make_invoices.py` (needs reportlab and poppler).

## How decisions are made

Every check returns an outcome and, if it matters, an action. The strictest action wins:
**Hold** (fraud risk) > **Reject** (vendor must fix) > **Review** (a person decides) > **Approve**.

| Stage | Checks | Action on failure |
|---|---|---|
| Read | Text layer, or OCR / page image for scans | Review if nothing readable |
| Extract | Rules reader always; LLM reader when a key is set. Disagreements are flagged | Review |
| Validate | Required fields; GSTIN format and checksum (with OCR repair); billed to our GSTIN; lines sum; GST = 18%; subtotal + GST = total; CGST+SGST vs IGST by state; invoice date | Reject for vendor errors on a clean PDF; Review if the read was OCR or the readers disagreed |
| Vendor & bank | Vendor found by GSTIN; approved; bank account and IFSC match master | Review (unknown or unapproved); **Hold** (GSTIN or bank mismatch) |
| Duplicates | Same vendor and same normalised number in the ledger; or same amount within 7 days | Reject (exact); Review (possible) |
| Purchase order | Explicit PO (normalised), or inferred from amount (60%) and item overlap (40%) with a minimum score and margin; PO open; cumulative billing within tolerance (lower of 1% or Rs 1,000) | Review |
| Decide | Strictest action; confidence (OCR, repaired GSTIN, inferred PO, reader disagreement); approve only if confidence is at least 70% | — |

All thresholds are in `engine/config.py`, and the most important ones are also sliders in the sidebar.

## Layout

```
app.py                 Streamlit UI: live run view, dashboard, master data
run_all.py             command-line regression over the demo invoices
engine/reader.py       text layer or OCR; renders scanned pages
engine/extract.py      rules reader, LLM reader (Claude tool use), cross-check
engine/gst.py          GSTIN checksum and OCR repair
engine/rules.py        all checks
engine/pipeline.py     stages, decision, explanation, ledger posting
engine/store.py        SQLite: vendors, POs, ledger, runs, stage audit log
data/*.csv             vendor master, purchase orders, seed ledger
invoices/*.pdf         demo invoices
tools/make_invoices.py generator for the demo invoices
```
