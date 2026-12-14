# Progress

Working log for the upgrade described in `SPEC.md`. Read this at the start of every session.

## Environment
- Python 3.12 virtual environment (kept outside OneDrive): `C:\Users\tarun\.venvs\invoice-to-decision`
  - Run things with `C:\Users\tarun\.venvs\invoice-to-decision\Scripts\python.exe` (or activate it).
- Tesseract 5.4 installed at `C:\Program Files\Tesseract-OCR` (found automatically even when not on PATH).
- Git identity is set for this repo only (`git config --local`).
- No AI keys configured yet. Put them in `.streamlit/secrets.toml` (git-ignored) or environment variables.
- When editing files from Python on Windows, always pass `encoding="utf-8"`.

## Milestones
| # | Milestone | Status |
|---|-----------|--------|
| M0 | Setup | done (baseline ALL AS EXPECTED; repo on GitHub) |
| M1 | Tests 1-6 | done (`pytest`: 24 passed) |
| M2 | Cross-check change, AI layer, Anthropic, picker, cache, cost, limits | done (needs an Anthropic key to confirm 9/9 live) |
| M3 | Gemini + OpenAI-compatible providers, grouped picker, compare mode | in progress |
| M4 | Per-visitor workspaces | not started |
| M5 | Work queue | not started |
| M6 | Accuracy tab + CLI | not started |
| M6b | AI email drafts + AI PO suggestions | not started |
| M7 | GitHub, Actions, Streamlit Cloud | not started |
| M8 | Polish + README | not started |

## Next
- M3: Gemini and OpenAI-compatible providers, verified catalogue entries, compare mode.

## Notes
- Sample 12 (phone photo) gave HOLD with Tesseract 5.4: OCR read the GSTIN's "06" as "OB". GSTIN repair now
  tries alternative readings and keeps the one the checksum confirms, so it is REVIEW as the fixtures expect.
- `pipeline.run(..., fields_override=...)` injects known fields (tests and evaluation only).

- Interface lives in `ui/` (theme, components, picker, one module per tab); `app.py` only lays out the page.
- Streamlit upgraded to 1.68 (theme fonts, badges, horizontal layouts). Anthropic uses structured outputs,
  not forced tool use (Sonnet 5.5 rejects forced tool use).
- With Tesseract 5.4, OCR of sample 12 reads the invoice number as "DpOS/..." and the total as "71 ,980", so
  even a perfect AI reader disagrees with the rules reader there and the invoice goes to REVIEW (safe).

## Open questions for the owner
- Which AI keys will be available (Anthropic at minimum)?
