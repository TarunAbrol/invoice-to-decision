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
| M2 | Cross-check change, AI layer, Anthropic, picker, cache, cost, limits | in progress |
| M3 | Gemini + OpenAI-compatible providers, grouped picker, compare mode | not started |
| M4 | Per-visitor workspaces | not started |
| M5 | Work queue | not started |
| M6 | Accuracy tab + CLI | not started |
| M6b | AI email drafts + AI PO suggestions | not started |
| M7 | GitHub, Actions, Streamlit Cloud | not started |
| M8 | Polish + README | not started |

## Next
- M2: cross-check change (SPEC section 3), then the AI provider layer (section 4).

## Notes
- Sample 12 (phone photo) gave HOLD with Tesseract 5.4: OCR read the GSTIN's "06" as "OB". GSTIN repair now
  tries alternative readings and keeps the one the checksum confirms, so it is REVIEW as the fixtures expect.
- `pipeline.run(..., fields_override=...)` injects known fields (tests and evaluation only).

## Open questions for the owner
- Which AI keys will be available (Anthropic at minimum)?
