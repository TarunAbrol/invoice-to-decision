# Invoice to Decision: upgrade and deployment spec

This folder is a working Python/Streamlit application. This document says what to add to it, how, and how to put it online. It is written for Claude Code. Read all of it, and `CLAUDE.md`, before changing anything.

The owner will run you on their laptop. When you finish, the app must be live on **Streamlit Community Cloud**, deployed from the owner's **personal GitHub** account.

---

## 1. What the app is today

**Vendor invoice PDF in, reasoned accounts-payable (AP) decision out.** A clerk uploads an invoice. The app reads it, checks it against the vendor master, purchase orders (POs) and the payment ledger, and returns one of four decisions:

| Decision | Meaning |
| --- | --- |
| APPROVE | Everything checks out. Added to the ledger and scheduled for payment. |
| REVIEW | A person must look. The app says what to look at and suggests options. |
| REJECT | Send it back to the vendor. The app drafts the email. |
| HOLD | Do not pay: a fraud signal, such as changed bank details. |

The demo buyer is Wide World Importers (San Francisco), built from Microsoft's Wide World Importers sample data
(section 16; rounds 2 to 3b used an India adaptation, described in sections 14 and 15). An account can set its own
company instead. All amounts are in US dollars; sales tax is 15%.

**Files**

| Path | What it does |
| --- | --- |
| `app.py` | Streamlit UI: tabs Process invoice, Dashboard, Master data; sidebar with policy settings |
| `engine/config.py` | Buyer details and policy thresholds (`Policy` dataclass) |
| `engine/reader.py` | Stage 1: PDF text layer (pdfplumber); scanned pages rendered (pypdfium2) and read with Tesseract OCR |
| `engine/extract.py` | Stage 2: rules reader (regex), AI reader (currently Claude only), cross-check, tax-inclusive back-calculation |
| `engine/taxid.py` | EIN check and OCR repair; bank routing-number check digit |
| `engine/rules.py` | Stages 3–6: validation, vendor and bank, duplicates, PO match and inference |
| `engine/pipeline.py` | Runs the 7 stages, decision priority, confidence, explanations, vendor emails |
| `engine/store.py` | SQLite storage: vendors, POs, ledger, runs, stages |
| `run_all.py` | Regression run of the nine samples (prints "ALL AS EXPECTED") |
| `tools/make_invoices.py` | Generates the sample PDFs |
| `data/*.csv` | Seed vendors, POs and ledger |
| `invoices/*.pdf` | 13 sample invoices: 9 "core" (01–09) and 4 "unseen" (10–13) |
| `tools/make_unseen_invoices.py` | Generates samples 10–13 |
| `fixtures/golden_fields.json` | Ground truth: what is printed on each sample, with its set (core or unseen) |
| `fixtures/expected_results.json` | For each sample: the decision a correct reader must produce, what the rules reader alone produces today, and the flags |
| `config/models.toml` | Catalogue of AI models (new; see section 4) |

**The 7 stages:** Read document → Extract fields → Validate invoice → Verify vendor & bank → Check duplicates → Match purchase order → Decide. Each stage produces checks (`pass`/`info`/`warn`/`fail`, with an action of REVIEW, HOLD, REJECT or none). The decision is the highest action (HOLD > REJECT > REVIEW; none → APPROVE). Confidence starts at 1.0 and drops for scans, repaired GSTINs, inferred POs and reader disagreement; an APPROVE below 0.70 becomes REVIEW. Read `engine/pipeline.py` and `engine/rules.py` for the full rules.

**Current state:** `python run_all.py` checks all 13 samples against `expected_decision_rules_only` (rules reader + Tesseract, no AI) and prints "ALL AS EXPECTED". Before you change anything, run it and confirm.

**The two sample sets.** The 9 core samples were written alongside the rules reader, so it handles all of them. The 4 unseen samples are what real vendors send and the rules reader wasn't written for:

| # | Situation | Correct decision | Rules reader alone |
| --- | --- | --- | --- |
| 10 | Unfamiliar layout ("Document No.", "Central Tax", "Net Payable") | APPROVE | REVIEW (can't find number, date, total) |
| 11 | One bundled lump-sum line; PO only implied ("against your purchase order dated…") | APPROVE, PO inferred | REVIEW (reads "dated" as the PO number) |
| 12 | Phone photo of a printed invoice: tilted, shadowed, JPEG | APPROVE | REVIEW (OCR misses the date) |
| 13 | Invoice number missing | REVIEW | REVIEW |

So the rules reader scores 10/13 with 0 false approvals: safe, but it sends good invoices to people. A good AI reader should score 13/13, and must return null for sample 13's number rather than invent one. **This comparison is the core evidence for using AI in this product.** Keep it prominent on the Accuracy tab and in the README.

These samples already caught one bug: when no subtotal was read, `_explain` crashed looking for over-billing data. It's fixed in `engine/pipeline.py` (only the over-billing check carries `over_by`/`remaining`); add a test for it.

---

## 2. Goals for this round, in priority order

1. **AI-agnostic reader with a model picker.** Visitors choose which AI reads the invoice (Claude, OpenAI, Gemini, DeepSeek, free models, or none) from a Perplexity-style picker, and can compare models side by side. Adding a model needs no code changes. Section 4.
2. **Tests and safety net.** pytest suite, GitHub Actions. Section 9.
3. **Work queue actions.** Approve / Reject / Hold with a reason, logged. Section 6.
4. **Accuracy page with model comparison.** Decision accuracy, field accuracy, false approvals, time and cost per invoice, compared across AI models. Section 7.
5. **Per-visitor workspaces**, so people using the public link don't see each other's runs. Section 5.
6. **Deploy** to Streamlit Community Cloud from the owner's GitHub. Section 10.
7. **Polish**: How it works tab, dashboard KPIs, README. Section 8.

**Out of scope:** user accounts, email inbox intake, ERP integrations, payments, multi-currency. Mention them in the README as next steps. (Accounts came in section 14, email intake in section 15.)

**Ground rules**

- **The AI reads; the rules decide.** No AI call ever makes or changes a decision. The AI only turns a PDF into fields.
- **The decision rules don't change** unless this spec says so. The regression samples must give the same decisions after every change.
- **Never crash a run.** Any AI problem (no key, network, quota, bad output) falls back to the rules reader with a visible warning.

---

## 3. One behaviour change in the cross-check

Today, `extract.compare` flags a disagreement whenever the two readers' values differ, including when one reader found nothing. That wrongly sends invoices to REVIEW when the rules reader simply had no text (for example, a scan on a server without Tesseract). Change it to:

| Situation | Result |
| --- | --- |
| Both readers have a value, and they differ (invoice number after `norm_invoice_no`, PO after `norm_po`, subtotal or total by more than ₹1) | **Disagreement**: check `consensus`, fail, REVIEW; confidence × 0.6 (as today) |
| One reader has a value, the other has none | **Unconfirmed**: check `consensus`, info, no action, "Rules reader could not confirm: PO."; confidence × 0.9 |
| The rules reader had no text at all (scan and no OCR) | Skip the cross-check; stage summary says "single reader" |
| All equal | `consensus` pass |

Update the confidence table and the How it works tab to match.

---

## 4. AI-agnostic reader

### 4.1 Design

Create a package `engine/ai/`:

```
engine/ai/
  __init__.py
  schema.py        InvoiceFields (pydantic model), JSON schema, the instructions prompt
  base.py          AIReader interface, AIReadResult, Usage, ModelSpec
  catalogue.py     loads config/models.toml, works out which models are available (key present)
  cache.py         SQLite cache of AI reads, keyed by (file hash, model id)
  limits.py        daily cap on fresh AI reads
  providers/
    anthropic_provider.py
    gemini_provider.py
    openai_compatible.py      covers DeepSeek, OpenRouter, Groq, Ollama and others
  reader.py        read_with_ai(model_id, pdf_bytes, page_images, text) → AIReadResult; the only entry point the engine uses
```

The interface every provider implements:

```python
@dataclass
class Usage:
    input_tokens: int
    output_tokens: int

@dataclass
class AIReadResult:
    fields: InvoiceFields        # validated
    usage: Usage
    latency_ms: int
    model_id: str                # catalogue id, e.g. "claude-haiku"
    input_mode: str              # "pdf" | "images" | "text"
    cached: bool = False

class AIReader(Protocol):
    spec: ModelSpec              # one block from config/models.toml
    def read(self, pdf_bytes: bytes, page_images: list[bytes], text: str) -> AIReadResult: ...
```

`engine/extract.py` stops importing `anthropic`. It calls `engine.ai.reader.read_with_ai(...)` and maps `InvoiceFields` into its existing field dict. Everything after Stage 2 is unchanged.

### 4.2 What each model is sent

Decided by the model's capabilities in `config/models.toml`:

| Capability | Sent to the model |
| --- | --- |
| `pdf_input = true` | The PDF file itself, plus the instructions |
| `pdf_input = false`, `image_input = true` | Page images: up to the first 2 pages, rendered with pypdfium2 at about 150 dpi, longest side ≤ 1600 px, PNG; plus the text layer or OCR text if there is any |
| both false | The text layer or OCR text only. If there is no text (a scan with no OCR), skip the AI and treat it as unavailable |

Record which was used (`input_mode`) and show it in the run detail.

### 4.3 Structured output, the same for every provider

`schema.py` defines one pydantic model, `InvoiceFields`, matching the field dict the engine already uses: `vendor_name, vendor_gstin, buyer_gstin, invoice_number, invoice_date, due_date, po_number, line_items[description, quantity, unit_price, amount], subtotal, tax_lines[type, rate, amount], tax_total, total, tax_inclusive, bank_account, ifsc, bank_change_notice`. All are nullable except the booleans and lists. Use **rate as a fraction** (0.09), as the current code does.

The instructions prompt is the one in `extract.py` (`PROMPT`), shared by all providers, with one extra line: "If only a total inclusive of GST is printed, set tax_inclusive true and leave subtotal and tax lines empty."

How each provider is asked for that structure:

| Provider | How |
| --- | --- |
| `anthropic` | Forced tool call: one tool `record_invoice` with the JSON schema as `input_schema`, `tool_choice={"type":"tool","name":"record_invoice"}`. PDF as a `document` content block (`source: {type: "base64", media_type: "application/pdf", data}`), placed before the text block |
| `gemini` | `google-genai` SDK: the PDF as `types.Part.from_bytes(data=…, mime_type="application/pdf")`, `response_mime_type="application/json"` with `response_schema`. Don't repeat the schema in the prompt |
| `openai_compatible` | `openai` SDK with `base_url` from the catalogue. Images as `image_url` parts with `data:image/png;base64,…` URLs. Ask for JSON with `response_format={"type":"json_schema", …}`; if the server rejects that, retry once with `{"type":"json_object"}` and the schema written into the prompt |

Then, for every provider: parse the JSON, validate it with `InvoiceFields.model_validate`. If validation fails, send one repair request ("Your output failed validation: <error>. Return corrected JSON only.") and validate again. If it still fails, raise `AIReadError`. Read token usage from each SDK's response and fill `Usage`.

Check each SDK's current documentation before writing its provider; APIs change. Timeouts: 45 s per call, one retry on rate-limit (429) or server (5xx) errors with a short backoff.

### 4.4 Choosing the model: a picker like Perplexity's

- Keys come from environment variables or `st.secrets` (Streamlit Cloud), never from code: `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`. Write one helper that checks both places. Visitors never enter keys; every call is billed to the owner's accounts.
- A model is **available** when `enabled = true` and its key is present (or `api_key_env` is empty, for local Ollama).
- A model is **listed for visitors** when it is available **and** has a `passed_eval` date in `config/models.toml` (it scored 13/13 decisions and 0 false approvals on the Accuracy tab; at minimum 9/9 core and 0 false approvals). Available models without one appear only under an "Experimental (not yet tested)" section, and only when env `SHOW_UNTESTED=true`. After a model passes the evaluation, update its `passed_eval` date in the file and commit; tell the owner.
- **The picker** replaces the "Use LLM reader (Claude)" toggle. Put it at the top of the Process tab (and mirror it in the sidebar):
  - Grouped by `family` in this order: Claude, OpenAI, Gemini, DeepSeek, Free models, then "None (rules + OCR, no AI)".
  - Each option shows its label and three small badges: cost per invoice (from prices and the last measured tokens, e.g. "~$0.0008/invoice"; "Free, limited" when `free_tier = true` and prices are 0; "price not set" when `prices_checked` is empty, never "$0"), typical seconds per invoice (from the last evaluation), and its tested score (e.g. "Tested 13/13") with the `passed_eval` date.
  - One model carries a "Recommended" tag: env `AI_DEFAULT_MODEL` (catalogue id), which is also the default selection. If unset: `claude-haiku` when listed, else None.
  - The choice lives in `st.session_state`, so it persists while the visitor uses the app.
- **Free and rate-limited models**: on a 429 or quota error, fall back to the rules reader and say so plainly: "Gemini Flash is busy or out of today's free quota. Used the rules reader; try another model." Count failures per model per day and hide a model from the picker for the rest of the day after 3 quota errors.
- Remove `use_llm` and `llm_model` from `Policy`; the selected model id is passed into `pipeline.run`.
- **Before using a model marked `verified = false`**, check its model id, capabilities and prices against the provider's official docs, update `config/models.toml`, set `verified = true` and fill `prices_checked`. For OpenRouter free models, pick a current vision-capable id ending in `:free`. Tell the owner which entries you changed.

### 4.4b Compare mode

On the Process tab, a **Compare models** toggle lets the visitor pick 2–3 listed models (plus None) and run the same invoice through each. Show:

- One column per model: decision chip, confidence, seconds, tokens and cost.
- A fields table with a column per model; cells that differ from the majority are highlighted.
- One line under the table: "All models agree" or "Models disagree on: total, PO".

Run each model in its own temporary workspace so comparisons never change the visitor's ledger or queue, and delete those workspaces afterwards. Cached reads are used unless "Fresh read" is ticked.

### 4.5 Cache, cost and limits

- **Cache**: table `ai_cache(file_hash, model_id, fields_json, usage_json, created_at)`, primary key `(file_hash, model_id)`, in a shared database (`data/shared.db`). A cached read is instant and free; the UI says "Cached AI read from 13 Dec 2026". The Process tab gets a "Fresh read (skip cache)" checkbox.
- **Cost**: `cost_usd = input_tokens × input_price / 1e6 + output_tokens × output_price / 1e6`. Store tokens, cost and latency with each run; show them in the run detail, the dashboard (total AI spend) and the accuracy page.
- **Daily limit** on fresh AI reads, to protect the keys on a public link: env `AI_DAILY_LIMIT` (default 200), counted in `data/shared.db`. Over the limit: fall back to the rules reader with the notice "Daily AI limit reached; used the rules reader."
- **Upload passcode** (optional): if env/secret `UPLOAD_PASSCODE` is set, uploading your own PDF asks for it. Samples never do.

### 4.6 Tests for this section

- A `FakeProvider` (returns fixed fields from `fixtures/golden_fields.json`) for unit tests; the engine runs end to end with it, with no network.
- Validation failure → one repair attempt → `AIReadError` → fallback to rules with a `warn` check. Test each step with the fake.
- Catalogue: availability depends on keys; only models with `passed_eval` are listed for visitors; unverified price shows "price not set".
- Quota errors: a fake provider raising a 429 triggers fallback and the plain-language notice; three in a day hide the model.
- Live provider tests in `tests/live/`, skipped unless that provider's key is set: read samples 01 and 06 and assert key fields match the golden values.


### 4.7 Two more places AI helps (and how they stay safe)

Both are optional extras on top of the reader. Neither can approve anything.

**A. AI-drafted vendor emails.** For REJECT and for REVIEW cases that need the vendor (over-billing, missing invoice number, PO unclear), offer "Draft with AI" next to the template email.

- The model receives only facts: vendor name, invoice number, the relevant check messages and amounts. Not the PDF.
- It returns a short, polite email in plain English that asks for exactly what's needed.
- **Check before showing**: every rupee amount, invoice number and PO number in the draft must appear in the facts it was given. If anything else appears, discard the draft and show the template with the note "AI draft discarded: it mentioned details not in the invoice."
- Label it "AI draft: review before sending". The app never sends email.
- With reader None, only the template is offered.

**B. AI-suggested PO for a person to accept.** When the PO check ends in REVIEW because no PO could be matched (nothing printed and no clear inference, or a printed PO that doesn't exist):

- Send the model the invoice's line items and amounts, plus this vendor's open POs (number, description, remaining amount). Ask for the best PO number, a one-sentence reason, and "none" if nothing fits.
- **The rules check the suggestion**: it must be one of the vendor's open POs, and the amount must fit within tolerance. If not, don't show it.
- Show it in the work queue as "Suggested: PO-2026-0178. Reason: same glass-partition work; amount equals the PO balance." with an **Accept suggestion** button. Accepting is a reviewer action with a logged reason; it re-runs the PO and amount checks with that PO and then approves only if everything passes.
- Eval: with the rules reader on sample 11, the suggestion must be PO-2026-0178.

Add both to the Accuracy tab as small extra checks: (A) drafts that passed the fact check / drafts made; (B) correct suggestions / suggestions made.

---

## 5. Per-visitor workspaces

Today all visitors share one SQLite file, so one person's test runs change what the next person sees (for example, running sample 03 twice turns the second run into a duplicate).

- Each visitor gets a **workspace**: a SQLite file `data/workspaces/<id>.db`, created and seeded from `data/*.csv` on first use.
- The workspace id lives in the URL query parameter `ws` (`st.query_params`). If it's missing, create a random short id and set it, so a page refresh keeps the same workspace and the link can be shared.
- `engine/store.py` functions take the database path (or a connection) instead of a module-level constant.
- `data/shared.db` holds what's global: the AI cache, daily usage counter and evaluation history.
- On app start, delete workspace files not touched for 7 days.
- "Reset demo data" resets only the current workspace.
- Add `data/workspaces/` and `data/*.db` to `.gitignore`.

---

## 6. Work queue (human in the loop)

A new tab, **Work queue**, listing runs that need a person: decisions REVIEW and HOLD, and REJECTs whose vendor email hasn't been marked sent. Show counts per decision at the top. Each item is an expander with the headline, flagged checks, next action, a PDF preview and the actions below, inside an `st.form` with a required **reason** (at least 5 characters).

| Decision | Actions |
| --- | --- |
| REVIEW | **Approve**: add a ledger row, status Approved, note "Approved by reviewer: <reason>". **Reject**: show the vendor email to copy. For over-billing, also **Approve partial**: ledger row with subtotal = amount remaining on the PO, status "Approved (partial)", note records the excess held |
| HOLD | **Keep on hold**. **Release**: only after ticking "I called the vendor on the number in the vendor master and confirmed the change"; adds a ledger row with that note. **Reject as fraud** |
| REJECT | **Mark email sent** |

Store every action in a `resolutions` table (run id, action, reason, amount, timestamp). Runs get a `queue_status` (`none`, `open`, `resolved`). Nothing is ever deleted. The run's audit trail in the Dashboard shows its resolutions.

Check: process 03 then 04, approve partial on 04, and the Master data tab shows PO-2026-0150 with ₹0 remaining.

---

## 7. Accuracy tab, with model comparison

A new tab, **Accuracy**. The labelled test set is the 13 samples with `fixtures/golden_fields.json` and `fixtures/expected_results.json`. Report the core set (01–09), the unseen set (10–13) and the total separately.

- The user picks one or more readers to evaluate (multi-select: None plus every available model) and whether to allow cached reads.
- For each reader: create a temporary workspace, process samples 01 → 13 **in order** with `today` pinned to 2026-12-12, compare against the fixtures, then delete the workspace. Show a progress bar. If a provider returns rate-limit errors (free tiers allow only a few requests a minute), wait and retry.
- Save each evaluation to `eval_runs` in `data/shared.db` (reader, time, summary, per-invoice results) and show the history.

**Show:**

1. **Comparison table**, one row per reader: decision accuracy on core (n/9), unseen (n/4) and total (n/13); **false approvals** (expected not APPROVE, got APPROVE: the costly error, should be 0); field accuracy (%); median and max seconds per invoice; AI cost per invoice and per 1,000 invoices.
2. **Confusion matrix** (expected × actual decision) for a selected reader.
3. **Field accuracy** per field and per invoice. Fields scored (15): vendor_name (case-insensitive, ignoring punctuation), vendor_gstin, buyer_gstin, invoice_number (exact), invoice_date, due_date, po_number (after `norm_po`; null equals null), subtotal, tax_total, total (±₹1, after tax-inclusive back-calculation), tax_inclusive, bank_account, ifsc, bank_change_notice, number of line items.
4. Download the results as CSV.

Expected: the rules reader (None) scores 10/13 with 0 false approvals, matching `expected_decision_rules_only`. A good AI reader should score 13/13 with 0 false approvals. With no AI and no Tesseract, the expected decisions are `expected_decision_if_scans_unreadable`.

Above the table, one sentence states the result in plain English, for example: "Rules alone handle the 9 familiar invoices but send all 4 unfamiliar ones to a person. Claude Haiku reads all 13 correctly at about $0.0008 per invoice." Use the measured numbers, never hard-coded ones.

Also add a command-line version: `python -m engine.evaluate --reader claude-haiku` (or `none`), printing the same table. Keep `run_all.py` working or replace it with this, and update the README.

---

## 8. Polish

- **How it works** tab: a simple diagram of the 7 stages (Graphviz via `st.graphviz_chart` or styled markdown), the decision priority, the confidence table, the rules in plain English, and a line on the AI design: "The AI reads; the rules decide. Any model can be plugged in."
- **Dashboard** KPIs for the workspace: invoices processed, auto-approved %, open in queue, ₹ approved, ₹ blocked by HOLD, ₹ duplicates prevented, AI spend, estimated hours saved (auto-approved × 6 minutes, labelled as an assumption and editable in the sidebar).
- Keep the current live stage view and decision card. Make sure everything reads well on a phone-width screen.
- Footer: "Demo with fictional companies and invoices. Don't upload confidential documents."
- An optional env `DEMO_TODAY` (ISO date) pins "today" for the engine, in case the samples' dates age out of the 180-day window.

---

## 9. Tests and CI

Use **pytest**. Put tests in `tests/`. All must pass with **no API keys and no network**; tests that need Tesseract are skipped with a clear reason if it isn't installed.

1. GSTIN: `27AAPFU0939F1ZV` valid, `27AAPFU0939F1ZA` invalid, all seven GSTINs in the seed data valid, `repair("O6AAEFD3318E1ZY")` returns `06AAEFD3318E1ZY` and `True`.
2. Normalisers: `norm_invoice_no("APX/42") == norm_invoice_no("APX-0042")`; `norm_po("PO/2026/0155") == norm_po("po 2026-155") == "PO-2026-0155"`; day-first dates (`04/12/2026` → `2026-12-04`).
3. PO inference on sample 06: PO-2026-0163 scores 0.90 and PO-2026-0171 scores 0.57 (2 decimals).
4. **Golden pipeline test**: inject the golden fields (bypass both readers via the fake provider or a test hook), run samples 01 → 13 in order on a fresh workspace with today = 2026-12-12, and assert decision, matched PO, PO method and flagged check ids against `fixtures/expected_results.json` (`optional_check_ids` may or may not appear; confidence within `confidence_range`).
5. **Rules reader test**: on the seven text samples (all but 05 and 06), the rules reader matches the golden values for invoice number, dates, PO (normalised), subtotal, tax total, total, both GSTINs, bank account, IFSC, tax-inclusive flag, bank-change notice and line-item count.
6. **Full regression with OCR** (skipped without Tesseract): all 13 samples, reader None, give `expected_decision_rules_only`.
7. AI layer tests from 4.6.
8. Work queue: approve partial on 04 leaves PO-2026-0150 at ₹0 remaining.

GitHub Actions workflow: on push, Ubuntu, Python 3.12, `apt-get install -y tesseract-ocr`, `pip install -r requirements.txt -r requirements-dev.txt`, `pytest`.

---

## 10. Deployment: GitHub and Streamlit Community Cloud

**This laptop may be shared with other work. Keep this project's identity and secrets inside the project:**

- Set git identity for this repo only: inside the repo run `git config user.name "<owner's name>"` and `git config user.email "<owner's personal GitHub email>"`, without `--global`. Ask the owner for both. Never change global git settings.
- Sign in to GitHub as the owner's **personal** account (`gh auth login` if GitHub CLI is installed, or a personal access token the owner types when git asks). Never write tokens into files, commit them or print them.
- `.streamlit/secrets.toml` and `.env` are already in `.gitignore`. Before every commit, check `git status` for anything that looks like a secret.
- The owner does every sign-in and pastes every key themselves.

**Steps** (pause for the owner at each sign-in):

1. Make sure the app runs locally with `streamlit run app.py` and `pytest` passes. Use Python 3.12 locally, the same version you'll pick on Streamlit Cloud.
2. Create a **public** GitHub repo under the owner's personal account, named `invoice-to-decision`. Push `main`.
3. At share.streamlit.io, sign in with that GitHub account, click **Create app**, choose the repo, branch `main`, main file `app.py`. In **Advanced settings**, pick Python 3.12 and paste the secrets in TOML format:

   ```toml
   ANTHROPIC_API_KEY = "..."
   GEMINI_API_KEY = "..."        # optional
   OPENAI_API_KEY = "..."        # optional
   DEEPSEEK_API_KEY = "..."      # optional
   OPENROUTER_API_KEY = "..."    # optional: one key for many providers and free models
   AI_DEFAULT_MODEL = "claude-haiku"
   AI_DAILY_LIMIT = "200"
   UPLOAD_PASSCODE = "..."       # optional
   ```

4. Pick a readable subdomain, for example `invoice-to-decision.streamlit.app`.
5. Deploy and test the live app: all nine samples, one queue action, one accuracy run per available model.
6. Every later push to `main` redeploys automatically.

**Known issues to plan for:**

- Linux packages (Tesseract) come from `packages.txt`. If the build fails during the apt step (this has happened on Community Cloud because of an outdated package source, unrelated to the app), temporarily empty `packages.txt` and redeploy. Scans are then read by the AI reader; without an AI key they go to REVIEW. The app must handle a missing Tesseract gracefully, and the Process tab should say "OCR not available on this server".
- Apps with no traffic for 12 hours go to sleep and take a short while to wake up. Open the app yourself before sharing the link.
- The server's disk is temporary: workspaces and the AI cache disappear on restart or redeploy. That's fine for a demo, because everything reseeds from `data/*.csv`.

---

## 11. Build plan

Work in this order. After each milestone: run the checks, commit with a clear message, and update `PROGRESS.md` (done, next, open questions). Sessions may be cut short; `PROGRESS.md` is how the next one picks up.

| # | Milestone | Done when |
| --- | --- | --- |
| M0 | Setup: venv (Python 3.12), install, run `python run_all.py`; `git init`, repo-local identity, first commit; `requirements-dev.txt` (pytest); `PROGRESS.md` | run_all prints ALL AS EXPECTED; first commit made |
| M1 | Tests 1–6 from section 9, before refactoring | `pytest` green |
| M2 | Cross-check change (section 3) and AI provider layer (section 4) with the fake provider; Anthropic provider; sidebar model picker; cache; cost; limits | Tests green; with an Anthropic key, all nine samples give `expected_decision` with Claude Haiku |
| M3 | Gemini and OpenAI-compatible providers (OpenAI, DeepSeek, OpenRouter); verify their catalogue entries; grouped picker with badges; free-tier quota handling; compare mode (4.4b) | Each provider reads samples 01 and 06 correctly when its key is set (skipped otherwise); compare mode shows two models side by side |
| M4 | Workspaces (section 5) | Two browser tabs with different `ws` don't see each other's runs |
| M5 | Work queue (section 6) | Approve partial on 04 leaves PO-2026-0150 at ₹0 remaining |
| M6 | Accuracy tab and CLI (section 7) | Comparison table shows 9/9 and 0 false approvals for each working reader |
| M6b | AI-drafted vendor emails and AI-suggested POs (section 4.7) | Sample 11 with reader None gets the suggestion PO-2026-0178; an email draft with an invented amount is discarded |
| M7 | GitHub repo, Actions, Streamlit Cloud deploy (section 10) | Live link works end to end |
| M8 | Polish and README (section 8) | All tabs work on a phone-width screen; README complete |

If time runs short, ship M0–M2, M4, M5 and M7 first with two listed readers (Claude Haiku and one free model, each with a passed evaluation), then the rest.

---

## 12. README (the public face of the repo)

Plain, confident writing about the product:

- One-paragraph pitch and the live link.
- A screenshot or GIF of the Process tab.
- The 7-stage pipeline and the decision rules table.
- **AI design:** "The AI reads; the rules decide." How to switch models; how to add a new one (one block in `config/models.toml`); why every AI output is validated and cross-checked.
- The nine sample scenarios and what each proves.
- Accuracy results per model (decisions, false approvals, field accuracy, seconds and cost per invoice).
- How to run locally and run the tests.
- Limitations and next steps: email inbox intake, ERP posting, 3-way match with goods receipts, a vendor portal for bank-detail changes.

---

## 13. Definition of done

- `pytest` passes locally and in GitHub Actions.
- On the live link, with at least one AI model configured: samples 01 → 13 on a fresh workspace give exactly the `expected_decision` values; the accuracy tab shows 13/13 and 0 false approvals for that model, and 10/13 for the rules reader.
- Switching the AI reader in the picker changes which model reads, and the run detail shows the model, input mode, tokens, cost and latency.
- Every model listed for visitors has a `passed_eval` date; compare mode works for any two listed models.
- The README and Accuracy tab show the rules-only vs AI comparison on the unseen samples.
- Every queue action has a logged reason; every run has a full audit trail.
- No secrets in the repo or its history.

**Demo walkthrough the app should make easy** (about 5 minutes; also in the README): process 01 (clean approve) → 07 (HOLD: changed bank account; who to call) → 05 (scan of an already-paid invoice caught as a duplicate despite a different number format) → 06 (scan with no PO: PO inferred, confidence drops) → 03 then 04 (partial billing, then over-billing with options; approve partial in the queue) → 08 (tax error, vendor email drafted) → 11 with the reader set to None (REVIEW) and then Claude Haiku (APPROVE, PO inferred) → 12 (phone photo read by the AI) → compare mode on sample 06 with two models → Accuracy tab comparing models on accuracy, time and cost → How it works tab.

## 14. Round 2: accounts, a database, real sample data and a product UI

- **Sign-in:** email + password (Supabase Auth) or Try the demo as a guest. A random session token in a 30-day
  cookie; only its SHA-256 is stored. No password reset or Google sign-in in this round. Streamlit Community
  Cloud strips cookies before they reach the app, so there a reload signs out (owner's call: leave it, say so).
- **Database:** Supabase Postgres, schema `goodinvoice`, not exposed through the Data API. Each statement for an
  account runs as role `authenticated` with `auth.uid()` = the account, and row-level security limits it to its
  own rows plus the shared demo rows (while it uses the demo company). SQLite stays for tests and local mode.
- **Demo company:** Wide World Importers (13 suppliers, 2,074 POs, 8,367 PO lines, 2,017 paid invoices) in
  rupees, with Indian GSTINs, states and IFSC codes and dates moved to 2026. The 13 samples were rebuilt on it.
- **Your own data:** Settings sets the company (name, GSTIN) the checks use, imports suppliers and POs from CSV
  (every problem named by file, row and column; nothing changes unless both files pass), or goes back to the demo.
  A new email account starts blank: no company and no demo rows, and Process invoice asks it to set up in
  Settings first; with its own data it uploads invoices and sees no samples. A guest, and a guest who signs
  up, keeps the demo company.
- **UI:** sidebar pages (Process invoice, Review, Insights, Suppliers & POs, Settings, How it works), no workspace
  id in the URL, one-line captions.
- Decision rules, thresholds and the strictest-wins order are unchanged.

## 15. Round 3: invoices by email, and PDFs that are part text, part scan

The brief says invoices arrive "all by email, all as PDFs", and that some PDFs have machine-readable text
while others are scanned images. This round lets an invoice reach the app by email and makes the reader
handle a PDF that mixes both kinds of page. The goal is that an evaluator can email an invoice, watch it
become a decision, and see in the trace which email it came from. Polish matters more than breadth: this is
a portfolio app.

**Not in this round:** sending email, checking the mailbox in the background, an address on our own domain,
mail providers other than Gmail, attachments other than PDF (no images, Word files or zips), photo uploads.
**Must never happen:** one account seeing another account's emails; the app password shown or logged;
anything in an email deciding an outcome, except a PO reference that the rules then check exactly like a
printed one.

### 15.1 Reading every page the right way

- `read_pdf` looks at each page. When the whole file has fewer than `MIN_TEXT_CHARS` (40) characters of text,
  every page is a scan, as before. Otherwise a page is read with OCR when it has fewer than 40 characters of
  text and a picture covering at least a quarter of it (`MIN_SCAN_AREA`); every other page is read from its
  text layer, so a nearly blank typed page ("Thank you") doesn't make a clean PDF an OCR read.
- `ReadResult.method` is `"text-layer"` (every page had text), `"ocr"` (every page scanned), `"mixed"` (some
  of each) or `"none"` (no text either way). `ReadResult` gains `scanned_pages`: the 1-based numbers of the
  pages read with OCR.
- In a mixed PDF the text is joined in page order. `images` holds every page rendered, so a model that reads
  images sees the whole document; only the scanned pages are OCR'd, and `ocr_confidence` comes from them.
- Confidence: a mixed read counts as an OCR read (`OCR_FACTOR`), because part of it came from OCR. The read
  stage says which pages were which, for example "Mixed PDF: page 1 from its text layer, page 2 scanned and
  read with OCR".
- If a scanned page of a mixed PDF can't be read (no OCR and no AI reader), the read stage says so with a
  REVIEW check, as it does for an unreadable scan.
- New sample **14**: page 1 is a typed cover letter with no invoice number, PO or amounts; page 2 is a scan
  of an invoice from a demo supplier, PO printed, against an open PO with room for it. After this round it
  is APPROVE, with and without an AI
  reader (before, only the letter was read: no GSTIN, so the vendor check suspected impersonation and held
  it). Its scanned text must read the same on CI's older Tesseract (see the GRD numbering in round 2: no
  capital I before a slash). Golden fields, expected results, `run_all.py` and the Accuracy evaluation cover
  14 samples; the first 13 keep their expected results. Sample 14 is in the core set, so a new evaluation's
  bar becomes 10/10 core with no false approvals. Models already listed stay listed; their published score
  shows the 13 samples they were tested on until the evaluation is run again (no re-test is required).

### 15.2 The mailbox

- One Gmail mailbox for the server, set by two secrets: `INBOX_ADDRESS` (ap-inbox@example.com on the live
  site) and `INBOX_APP_PASSWORD` (a Gmail app password; spaces are ignored). Both are read only through
  `get_setting`, and never printed or logged. Without both, real email is off; sample emails still show.
- Each account gets its own address through Gmail's plus addressing: `<local>+<code>@<domain>`, for example
  `ap-inbox+3f9a1c0b7e2d@example.com`. The code is 12 random lowercase hex characters, unique, created with
  the account (a Postgres column default; in a SQLite workspace, when the workspace is created or upgraded).
  Existing accounts get one from the migration. A guest who signs up keeps theirs (same account row).
- Checking mail: IMAP over SSL to `imap.gmail.com:993`, read-only (the app never marks, moves or deletes
  mail). It searches the folder with the `\All` special-use flag (All Mail, so archiving in Gmail doesn't
  hide an email; Spam and Trash are not searched) for emails sent to the account's address, received in the
  last 30 days, newest first, at most 20 per check. The search uses Gmail's own search syntax over IMAP
  (`X-GM-RAW`); the exact query is checked on the real mailbox. Whatever the search returns, an email is kept
  only if its `Delivered-To`, `To` or `Cc` header contains the account's address, so a search quirk can never
  bring in another account's email. Emails already kept (by Gmail's message id, `X-GM-MSGID`) are skipped
  without downloading them.
- When: the first time a person opens the Email source in a session, and whenever they click **Check mail**.
  15-second timeout. On any failure, one line ("Couldn't reach the mailbox. Try again in a minute.") and the
  list still shows what was already kept. Errors are logged by type only.

### 15.3 What is kept from each email

- New table `inbox`, in Postgres (own rows only, through row-level security: select, insert, delete) and in
  SQLite workspaces: `id`, `tenant_id`, `message_id` (Gmail's id, as text), `part_no` (1, 2, ... for each PDF;
  0 when the email has none), `received_at` (ISO), `sender` (name and address), `subject`, `body` (plain
  text, first 2,000 characters; HTML is turned into text), `file_name`, `pdf` (bytes), `file_hash` (SHA-256),
  `note` (why it can't be processed, or empty). Unique on `(tenant_id, message_id, part_no)`.
- The email kept and shown is the one that arrived: for a forward, the person who forwarded it, with a
  subject like "Fwd: ...". The app doesn't try to dig the vendor's original out of a forward.
- One row per PDF. A PDF is any part whose content type is `application/pdf` or whose file name ends in
  `.pdf`, including parts of a forwarded email (forwarded inline, or attached as an `.eml`).
- At most 5 PDFs per email (more are skipped), each at most 5 MB. A bigger one gets a row with the note
  "Larger than 5 MB" and no bytes. An email with no PDF gets one row (part 0) with the note "No PDF attached".
- Storage limits, so the free 500 MB database can't fill up (it is 14 MB today): at most 25 MB of email PDFs
  per account and 200 MB across all accounts. Past either, new PDFs get a row with the note "Not kept: storage
  limit reached" and no bytes.
- Rows are never changed after they are written. Reset workspace leaves them; guest clean-up deletes them
  with the account.
- Whether an email was processed is not stored on it: it was if a run in the workspace has the same file
  hash, and the list shows that run's decision.

### 15.4 Sample emails

- An account on the demo company sees four sample emails below its own (its own newest first, so an email
  just sent is the one selected), labelled **Sample**. They are
  bundled (`data/sample_emails.json`, attachments from `invoices/`), not stored per account, and can be
  processed any number of times:
  1. Litware, "Invoice LIT/2026/0203", with sample 01: the happy path.
  2. Graphic Design Institute, "Invoice GRD/2026/0087 against PO-2026-0022", with sample 06: a scan with no
     PO printed, so the PO comes from the email.
  3. The supplier of sample 14, a short "invoice attached" email, with sample 14: the mixed PDF.
  4. Northwind Electric Cars, "Invoice to follow", with no attachment: shows "No PDF attached".
- An account on its own data sees no sample emails: they are billed to the demo company.

### 15.5 A PO taken from the email (an implied PO reference)

- PO references are found by the rules, not by AI, in the email's subject and body and in those of any email
  attached to it (a forward sent as an attachment), with the same normaliser
  as the invoice (`norm_po`): PO-2026-0022, PO/2026/22 and "PO 2026-0022" are all PO-2026-0022.
- Used only when the invoice has no PO printed. Of the references, those that are this vendor's POs count:
  - exactly one: matched as if printed, method `"email"`, and every usual PO check runs (open, amount within
    the remaining balance and tolerance). The check says so: "No PO printed. The email names PO-2026-0022,
    one of this vendor's POs: matched ...".
  - none or more than one: the PO is inferred as today, and an info check says what the email named and why
    it wasn't used.
- If the invoice prints a PO and the email names a different one of this vendor's POs, the printed one is
  used, with a warning check: "The email names PO-X but the invoice prints PO-Y; matched the invoice's." No
  action: the invoice is the document of record.
- Confidence: a PO from the email counts like an inferred one (x0.9, `PO_INFERRED_FACTOR`); the factor's
  label becomes "No PO printed: PO inferred, or taken from the email". `MIN_CONFIDENCE` and every other rule
  stay as they are.
- Samples and uploads have no email, so nothing changes for them.

### 15.6 In the app

- Process invoice, "Choose an invoice": the source control gets **Email**. Demo company: Sample invoice ·
  Email · Upload a PDF (default Sample invoice). Own data: Email · Upload a PDF (default Email).
- Email shows, in this order:
  - "Forward invoices to" and the account's address, copyable; or "Email intake isn't set up on this server"
    when the secrets are missing.
  - The caption "Emails go to a shared demo mailbox. Don't send confidential documents."
  - **Check mail**, with "Checked 10:42" after a check.
  - A select of what arrived, newest first: "15 Dec 10:40 · Asha Rao · Fwd: Invoice SP/2026/0412 ·
    invoice.pdf · New" (or the decision of its run; "Sample" for the bundled ones). Times are India time.
  - From, subject and the first lines of the body, as plain text (never rendered as HTML), then the PDF
    preview as today. An item with a note shows the note, and Run process is disabled.
  - With nothing yet: "No emails yet. Forward an invoice to the address above, then click Check mail."
- `UPLOAD_PASSCODE`, when set, applies to email PDFs as it does to uploads; samples and sample emails never
  need it.
- A run from email passes the email to `pipeline.run(..., email={"sender", "subject", "received_at",
  "body"})`. The read stage summary starts "From email: <sender>, "<subject>"." The result keeps the email
  (without the body) so the decision card can show a **From email** chip, and the Review queue shows the same
  line.
- Compare mode on an email item compares the readers on its PDF only, without the email's PO, and says so in
  one caption.
- How it works: email intake, mixed PDFs, the PO from email, and the new factor label. README: how to set up
  the two secrets, and the limits (checked on demand, one shared demo mailbox, Gmail only).
  `.streamlit/secrets.toml.example` gains the two keys.

### 15.7 Tests (no network, no keys)

- Reader: a mixed PDF reads both pages, only the scanned page goes to OCR (OCR faked), method `"mixed"`;
  text-only and scan-only PDFs behave as before.
- Email parsing from raw bytes (stdlib `email`): a PDF attachment; `application/octet-stream` named `.pdf`;
  forwarded inline; forwarded as an attachment; HTML-only body; no PDF; a PDF over 5 MB; more than 5 PDFs;
  the per-account and overall storage limits.
- PO references from email text; `match_po` with an email PO: used when none is printed; the printed one wins
  with a warning; another vendor's PO, or two candidates, falls back to inference with a note.
- Mailbox fetch against a fake IMAP server: read-only, searches only the account's address, skips emails
  already kept, drops an email whose headers don't name the account's address; a failure gives the one-line
  message and the password never appears in the log.
- Storage: keeping the same email twice adds nothing; accounts see only their own rows (Postgres suite);
  guest clean-up removes them.
- Pages: the Email source shows the account's address; sample email 2 runs end to end to APPROVE with the PO
  from the email and the "From email" line; an own-data account sees no sample emails; with the mailbox off,
  the message shows and the sample emails are still there.
- Regression: `run_all.py` and the expected results include sample 14; samples 01-13 are unchanged.

### 15.8 Owner steps

Create the Gmail, turn on 2-Step Verification, create the app password, add a filter (`filename:pdf`, never
send to Spam), and add the two secrets in Streamlit. The migration is applied to Supabase through the
connector, as in round 2.

**Left to the builder:** the exact IMAP calls and Gmail search query (confirmed on the real mailbox once the
secrets are in place); the layout inside the Choose an invoice card; which supplier and PO sample 14 uses,
within the rules above; wording, within the copy rules (short, neutral).

### 15.9 Vendors send to the AP mailbox, which forwards to the app (owner decision, 2026-12-15)

Vendors keep emailing the company's own AP mailbox. The company sets that mailbox, once, to forward invoice
emails to its address on the app's mailbox. The app never signs in to the company's mailbox.

- **A readable address.** An email account's code is its sign-in address before the @ (and before any +), in
  lower case, keeping only letters, digits, dots, hyphens and underscores: asha@company.example gets
  `<mailbox>+asha@gmail.com`. When another account already has that code, the next is `asha-2`, and
  so on. It replaces the random code at sign-up, or at the next sign-in for an existing account. Guests and local
  files keep a random code. Mail sent to an old code is no longer picked up.
- **AP email** in Settings → Your company (optional, checked to look like an email address). Supabase: column
  `accounts.ap_email`, read and changed by the account (migration `goodinvoice_ap_email`).
- **Process invoice → Email** shows "Your goodinvoice address", the address, and "Forward invoices from
  <AP email> to this address. Vendors keep sending to <AP email>." (without an AP email: a line pointing to
  Settings). A **Set up forwarding** expander gives the steps for Gmail (add a forwarding address, confirm the
  code, a `has:attachment filename:pdf` filter that forwards) and Outlook (a rule: has attachment → forward to).
- Gmail's confirmation email (from `forwarding-noreply@google.com`, the code in its subject as `(#123456789)`)
  arrives at the account's address: the list labels it "Forwarding code 123456789" and selecting it shows the
  code to type into Gmail.
- Anyone who knows an address can send to it, as anyone can email a real AP mailbox; every invoice still goes
  through the seven stages, so a fake one is held, rejected or sent for review.

---

## 16. Round 4a: the US demo company (owner decision, 2026-12-15)

The demo company is Wide World Importers as Microsoft published it: a US wholesaler in San Francisco, paying in
US dollars. The India adaptation (round 2) is retired. Decision rules, thresholds and the strictest-wins order
stay as they are, except where this section says so.

| Area | India (round 2) | US (this round) |
| --- | --- | --- |
| Buyer | Wide World Importers India Pvt Ltd, GSTIN, Bengaluru | Wide World Importers, 1 Wide World Way, Suite 14, San Francisco, CA 94129 |
| Money | rupees (WWI dollars x 85), Indian digit grouping | WWI's own US dollar amounts, shown as $1,234.56 |
| Tax | GST 18%, as CGST + SGST or IGST | Sales tax at 15%, one line (WWI's own rate on its supplier invoices) |
| Supplier ID | GSTIN, with checksum and OCR repair | EIN (12-3456789): two digits, a hyphen, seven digits; the first two must be an IRS prefix in use |
| Bank | account + IFSC | account + ABA routing number (9 digits with the ABA check digit) |
| Dates | day-first | month-first: 12/04/2026 or Dec 4, 2026 |
| Suppliers | WWI brands with Indian legal names, cities, phones | WWI's own names ("Contoso, Ltd."), cities, ZIP codes and phone numbers |
| Invoice numbers | LIT/2026/0203 (per financial year, as GST requires) | LIT-2026-0203 (per supplier, per year) |
| Times shown | India time | US Pacific time |
| Dates moved | WWI's last day becomes 11 Dec 2026 | unchanged |

**Checks that change**

- **Vendor EIN** (was Vendor GSTIN). Wrong shape or an unused prefix: fail, REVIEW ("typo, misread or fake").
  Valid only after turning OCR letters in digit places back into digits (O to 0, I/L to 1, S to 5, B to 8, Z to 2):
  info, and confidence x0.95 as before. Otherwise pass.
- **Billed to us.** Our company name must be on the invoice. Names are compared after lower-casing and dropping
  punctuation and legal endings (Inc, LLC, Ltd, Corp, Corporation, Co, Company). Not found: warn, REVIEW ("this
  may be another company's bill").
- **Sales tax** (was GST amount): 15% of the subtotal, within the rounding slack. Same outcomes as before (REJECT
  on a text PDF, REVIEW on a scan). A total marked as tax-included is split back at 15%.
- **GST type** is removed: the US has nothing like it.
- **Known vendor.** Matched by EIN. With no EIN on the invoice, a supplier whose name matches (0.85 or more) is
  matched by name: pass, "matched by name; no EIN on the invoice". US invoices often leave the EIN off, so this is
  not a fraud signal. An EIN that differs from the master's for a matching name is still HOLD.
- **Bank details.** Account or routing number different from the master: HOLD, as before.
- **Policy amounts in dollars:** over-billing cap $10 (was Rs 1,000), rounding slack $0.05 (was Rs 1).

**Readers.** The rules reader knows US labels (Invoice #, Invoice No., PO #, Bill To, Subtotal, Sales Tax, Total,
Amount Due, Balance Due, Routing, Account, EIN / Tax ID). The AI reader's fields become `vendor_tax_id`,
`bill_to` and `routing_number`; its prompt describes a US invoice with month-first dates.

**Samples.** The 14 samples keep their scenarios, POs and expected decisions, rebuilt on the US data and US
layouts. Sample 02 (was "IGST") is a multi-line services invoice whose PO is printed as PO/2026/2060.

**Your own company.** Settings → Your company asks for the company name and AP email (no tax number). The
suppliers file has `vendor_id, vendor_name, tax_id, bank_account, routing_number` (required columns; `tax_id`
may be blank) and `payment_terms_days, city, state, phone_on_file, category` (optional). An EIN or routing number
that is filled in must be valid.

**Live database.** A migration renames the supplier columns (`gstin` to `tax_id`, `ifsc` to `routing_number`,
`state_code` to `state`) and drops the company GSTIN and state. When the owner approves the release, the shared
demo rows are replaced with the US data. The owner decides whether earlier activity (runs, approvals) is cleared.

**Not in scope.** Links to accounting systems (Oracle, SAP, NetSuite, QuickBooks): importing suppliers and POs
from CSV stands in for them. Per-supplier tax rates.

## 17. Round 4b: company workspaces and roles (owner decision, 2026-12-15)

A company, not a login, owns the work. Several people work in one company, each with their own login, and the
app records who did what.

- **Company.** Holds the data (suppliers, POs, ledger, runs, the review queue), the company name, the AP email,
  the goodinvoice address (named after the company: `<mailbox>+acme@gmail.com`) and whether it uses the demo
  company. Each login belongs to exactly one company.
- **Roles** (owner's choice, 2026-12-15: two roles, Admin and Clerk, to keep the build short):
  | Role | Can |
  | --- | --- |
  | Clerk | Process invoices (upload, email, samples), see everything, add notes |
  | Admin | Everything a Clerk can, plus clear the review queue (approve, approve partial, reject, keep on hold, release, mark email sent) and Settings: company, AP email, suppliers and POs, policy, members and invites |
- **Joining.** A new email that nobody invited becomes the Admin of a new, empty company. An Admin invites a
  teammate by email with a role; the teammate signs up (or signs in) with that address and joins the company.
  Invites expire after 7 days and can be cancelled. The app does not send invite emails: the Admin tells the
  teammate. Supabase's Confirm email stays off in this demo (owner decision, 2026-12-15), so whoever signs up
  first with an invited address joins; a real deployment turns Confirm email on so only its owner can.
  Someone already working with teammates isn't moved by an invite; a company of one is simply left.
- **Members.** Admins change roles and remove members. A company always keeps at least one Admin. A removed
  member starts an empty company of their own on their next click.
- **Notes.** Anyone in the company can add a note to a review item; a note leaves the item open.
- **Who did what.** Every run, queue action and settings change records the member who did it, and the run's
  audit trail shows names.
- **Assigned reviewer.** A queue item can be assigned to an Admin; the queue can show "Assigned to me".
  *Not built: dropped by the owner on 2026-12-15 to finish sooner; a next step.*
- **Guests.** "Try the demo" stays a one-person company on the demo data, as Admin, with no invites.
- **Existing accounts** become one-person companies (as Admin) with the same data.
- The database keeps each company's rows to its members (row-level security, `goodinvoice.my_company()`); the
  engine checks the role before every change. *Role checks in the database itself (a Clerk's connection unable
  to close a queue item or change Settings) were dropped by the owner on 2026-12-15 to finish sooner; a next
  step.*

## 18. Send to vendor (owner decision, 2026-12-16)

Every email the app drafts to a vendor (the template email on the decision card, a checked AI draft, and the email
shown after a Reject in the queue) gets a **Send to vendor** button. It opens the person's own mail app through a
`mailto:` link with the subject and message filled in; the person checks it and presses Send there. The app
itself still sends no email.

- **The address** (owner's choice): the sender of the email the invoice came in. It is left blank for uploads
  and samples, when the sender isn't a plain address, and when the sender is at the company's own domain (the
  domain of the AP email in Settings: a colleague who forwarded the invoice by hand). The person types it in.
- *Not built:* an email column in the supplier list, so the address is known for every invoice (a database
  change; a next step).

## 19. Demo polish (owner decision, 2026-12-16)

For the interview demo (the brief grades a live run view, a dashboard and 2–4 edge cases of our own):

- **Four headline edge cases**, shown first on How it works, marked "Edge case:" in the sample picker and listed in
  the README: one PO split across invoices where the second overshoots (03 then 04); a scan with no PO and two
  open POs (06); bank details that differ from the vendor master (07); a duplicate in disguise (05).
- **Process all sample invoices** on an empty dashboard of the demo company: every sample through the real
  pipeline, in order, with the rules reader and OCR (no AI calls), with a progress bar.
- **Honest live view:** a stage under a millisecond shows "<1 ms" (not "0 ms"), and the live run says it is slowed
  to the pace setting so a viewer can follow; the times shown are real.
- A Review headline no longer doubles the full stop after a name ending in "Inc.".
- Dashboard dollar cards show $2.71M from a million up (the exact figure in the card's help), so they never cut off.
