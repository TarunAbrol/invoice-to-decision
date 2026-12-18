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
| M3 | Gemini + OpenAI-compatible providers, grouped picker, compare mode | done (live checks need keys) |
| M4 | Per-visitor workspaces | done (each visitor's runs in `data/workspaces/<id>.db`, id in `?ws=`) |
| M5 | Work queue | done (03 then 04, approve partial: PO-2026-0150 shows ₹0 remaining) |
| M6 | Accuracy tab + CLI | done (rules reader: 10/13, 0 false approvals, 92% fields) |
| M6b | AI email drafts + AI PO suggestions | done (fact check, rules-checked suggestions, Accept suggestion) |
| M7 | GitHub, Actions, Streamlit Cloud | done (Actions runs pytest + run_all on every push; live at https://goodinvoice.streamlit.app) |
| M8 | Polish + README | done (How it works tab, dashboard KPIs, DEMO_TODAY, README, phone layout, screenshot) |

| R2 | Round 2: WWI India data, storage layer, Supabase schema + RLS, company + CSV import, sign-in (email + demo guest), pages UI, blank new accounts | live on Supabase (project goodinvoice); CI green |
| R3 | Round 3 (SPEC section 15): mixed PDFs read page by page, sample 14, email intake (per-account forwarding address on one Gmail, sample emails, PO from the email) | built on branch `v3`; rules reader 11/14, 0 false approvals |
| R3b | AP mailbox forwards to the account's goodinvoice address (SPEC 15.9) | live |
| R4a | US demo company (SPEC 16): Wide World Importers in San Francisco, dollars, 15% sales tax, EINs, routing numbers, US layouts | live (2026-12-15); rules reader 12/14, 0 false approvals |
| R4b | Company workspaces with Admin and Clerk roles (SPEC 17) | live (2026-12-15) |
| R4c | Send to vendor: drafted vendor emails open in the person's mail app (SPEC 18) | live (2026-12-16) |
| R4d | Demo polish: four headline edge cases, Process all sample invoices, honest stage times (SPEC 19) | live (2026-12-16) |
| R4e | AI reader: Muse Ember switched off (its free version is gone); Gemini 3.5 Flash-Lite with the owner's free Google AI Studio key | live (2026-12-17); Gemini passed 14/14, 0 false approvals |

## Run all new (2026-12-18)
- Owner testing four emails: the Decision card kept showing the last run whatever email was chosen, and an email's status was cut off the end of its line.
- Now the result shown is the chosen invoice's own latest one (read from its runs), every email line starts with its status, with a "4 new · 1 processed" count, and **Run all new** runs every new email (or every new uploaded PDF; uploads take several files) in the live view, then shows a Batch results card. Sample emails stay one at a time. `ui/batch.py`; tests in `tests/test_batch.py`.

## Short titles (2026-12-18)
- Owner: card titles read like AI filler ("Every rule, in plain English", "Where the AI fits").
  Every card title and section heading is now three words at most; `tests/test_copy.py` keeps it that way.

## AI reader change (2026-12-17)
- OpenRouter ended the free version of Muse Ember 1.1: `meta/muse-ember-1.1:free` answers 404 "unavailable for free"
  (paid: `meta/muse-ember-1.1`, $0.07 / $0.35 per million tokens). Every read fell back to the rules reader, so the
  entry is now `enabled = false`, and no OpenRouter model is listed for visitors.
- Free OpenRouter models tried on the live Accuracy tab: Gemma 4 31B (~85 s an invoice) and Gemma 4 26B (~75 s) on
  the free Google AI Studio host, stopped early as too slow for a live demo; Nemotron 3.5 Super VL (~25 s) read 11 of
  14 before the day's free requests ran out (not saved). OpenRouter's free limit is 50 requests a day per account.
- Owner's choice: Gemini through their own free Google AI Studio key. `gemini-flash` (Gemini 3.5 Flash-Lite, stable,
  free tier per ai.google.dev/gemini-api/docs/pricing, checked 2026-12-17) needs no code change: the owner adds
  `GEMINI_API_KEY` to the Streamlit secrets, it is evaluated on the live Accuracy tab, and if it passes its
  `passed_eval` date is set and the owner sets `AI_DEFAULT_MODEL = "gemini-flash"`.
- First live Gemini evaluation (key just added): all 14 reads fell back within ~1.5 s each, and the warning didn't
  say why. An evaluation's "not saved" warning now ends with the first fallback's reason (`engine/evaluate.py`).
  The reason was the app's own `AI_DAILY_LIMIT = "40"`, used up by the day's free-model tests; the owner raised it
  to 200 (OpenRouter's 50-a-day free cap no longer matters: no OpenRouter model is listed for visitors).
- Live evaluation 2026-12-17: Gemini 3.5 Flash-Lite 14/14 (10/10 core, 4/4 unseen), 0 false approvals, 100% fields,
  4.1 s median, 4/4 email drafts. One read first hit Google's temporary "503 high demand"; the re-run read it.
  `passed_eval = "2026-12-17"`; the owner's `AI_DEFAULT_MODEL = "gemini-flash"` makes it the default. The cost badge
  shows the paid-tier price ($0.0012 an invoice); on the owner's free key it costs nothing.

## Demo polish (2026-12-16)
- The assignment brief (Deliverable 1, PS-1 Finance/AP) grades a live, runnable process, the UI (live run view and a
  dashboard of history, status and outputs) and 2–4 edge cases of our own. SPEC 19: the four edge cases
  (`ui/tabs/how.py` EDGE_CASES, sample picker, README), `engine/demo.py` Process all sample invoices on an empty
  dashboard, "<1 ms" stage times with a slow-motion caption, the "Inc.." headline fix. Tests: `tests/test_demo_polish.py`.
- Owner, before the interview: decide whether the upload passcode stays on; rehearse in a fresh browser the day
  before; open the app before the call so it isn't asleep; keep the rules reader in mind if the free AI limit runs out.
- Not done (owner's choice): connect the AP mailbox, the agent, Outlook; the impersonator name match (a rule change).

## Send to vendor (2026-12-16)
- SPEC 18, owner's choices: the button goes on vendor emails only (not team invites); the address is the sender
  of the email the invoice came in, blank otherwise. `engine/compose.py` builds the `mailto:` link
  (`tests/test_compose.py`); `ui/components.send_button` is used by the decision card, the AI draft and the
  queue's after-Reject email. No database change. Released 2026-12-16 (no reboot needed). Live check: sample
  08 shows Send to vendor with the right subject and message; the app's frame allows popups that escape the
  sandbox, so the link opens outside it. Whether a mail window appears depends on the computer's default mail app.
- Next (owner to decide): an AI agent in the product, for example one that investigates a review item (searches
  the forwarded mail, looks up the PO and ledger, re-runs the rules) and drafts the reply, with no power to
  decide anything.

## Released (rounds 4a and 4b, 2026-12-15)
- Both migrations were dry-run on the live project in a rolled-back transaction (constraint names, a member's
  insert and select, another company seeing nothing), then applied. `v4` merged into `main`. At the owner's
  request the old India-era runs and their ledger row were cleared, and the companies renamed Wide World Importers.
- After the deploy, Streamlit Cloud kept the old sign-in module loaded (`'SignedIn' object has no attribute
  'role'`) until the app was rebooted (Manage app → Reboot app). Reboot after any release that changes `ui/auth.py`.
- Live check: guest sign-in shows "Guest · Admin"; sample 01 approved; Settings → Team shows the guest message.
- Supabase advisor: leaked password protection is off (an Auth setting, owner's call).

## Next
- Next steps the owner set aside on 2026-12-15: assigned reviewer ("Assigned to me"), role checks in the database
  itself (a trigger and Admin-only policies), Confirm email on for invites.

## Round 4b (2026-12-15)
- SPEC 17, owner's choices: two roles (Admin, Clerk); invites by email with Confirm email off, said in the README
  as a demo limitation; to finish sooner, no assigned reviewer, no role checks in the database itself, and a
  short review of the migration instead of the whole branch.
- `engine/teams.py`: companies, members (one company per login), invites (7 days, cancel), roles, the last
  Admin kept. Sign-in builds the person (`teams.actor_for`) on every run, so a role change or removal applies on
  the next click; `db.Tenant` carries the name and role.
- The company profile and mailbox code live on `companies` in Supabase (the local file keeps its accounts row);
  the code is named after the company once (acme-traders). Settings changes, runs and queue actions record who.
- The engine refuses a Clerk's Admin actions (`teams.require_admin`); a note is open to everyone and leaves the
  item open. Settings → Team (`ui/tabs/team.py`); Clerks see Settings read-only and use the standard policy.
- Migration `20261218000001_goodinvoice_teams.sql`: each account becomes a company with the same id, so no row
  moves; `tenant_id` points at companies; policies use `goodinvoice.my_company()`; accounts become server-only.
  Applied to live 2026-12-15. `tests/pg` updated but not run (no test database).

## Round 4a (2026-12-15)
- SPEC 16. `engine/gst.py` replaced by `engine/taxid.py` (EIN shape and IRS prefix, OCR repair O/I/L/S/B/Z,
  routing check digit). Data rebuilt by `tools/build_wwi_data.py`; all 14 samples regenerated on Letter paper
  (`02_fabrikam_multiline_igst.pdf` became `02_fabrikam_multiline_services.pdf`).
- Billed to us is matched on the company name (`parse.same_company`), so Settings asks only for a name and the
  AP email. The GST type check is gone; a tax line's label no longer matters.
- Sample 12 (phone photo) now reads correctly with Tesseract 5.4, so the rules reader approves it (12/14). If CI's
  Tesseract misreads it, the decision is REVIEW, never an approval.
- An old local workspace file with India columns is rebuilt on first use (`store._retire_india`).

## Round 3b (2026-12-15)
- Owner decision: vendors send to the company's AP mailbox, which forwards to the account's goodinvoice address
  (SPEC 15.9). Email accounts get a readable code from their sign-in address (asha); AP email in
  Settings; forwarding steps and Gmail's confirmation code in Process invoice → Email. Migration
  `20261216000002_goodinvoice_ap_email.sql`. The sign-in-email route to the plain address was built, then set
  aside (git stash on v3b) in favour of forwarding.

## Round 3 (2026-12-15)
- Built on branch `v3` (not yet merged): a page with almost no text and a picture covering at least a quarter
  of it is read with OCR, the rest from the text layer (method "mixed"); sample 14 (cover letter + scanned
  invoice) approves; the old reader would HOLD it. Email intake: `engine/mail.py` (parse), `engine/mailbox.py`
  (read-only IMAP, Gmail `X-GM-RAW deliveredto:` search), `engine/inbox.py` (storage, limits, sample emails),
  `ui/email_source.py`. The real mailbox address is only in Streamlit Secrets, never in the repo.
- To do before merging: apply `supabase/migrations/20261216000001_goodinvoice_inbox.sql` to project
  `goodinvoice` (check the default code, RLS and a rolled-back insert as the authenticated role).
- Owner: create the app password for the app's Gmail, add `INBOX_ADDRESS` and `INBOX_APP_PASSWORD` to the
  Streamlit secrets, add a Gmail filter (`filename:pdf`, never send to Spam), then forward a test invoice.
- After the secrets are set: confirm the Gmail search finds a forwarded email on the live app.

## Round 2 (2026-12-15)
- Done: Supabase project `goodinvoice` (migrations, advisors, live RLS check), Secrets set by the owner, `v2`
  merged into `main`. Live check: demo data loaded (13 suppliers, 2,074 POs, 8,367 PO lines, 2,017 ledger rows),
  Try the demo works, sample 06 APPROVE with the AI reader + OCR cross-check.
- Found live: Streamlit Community Cloud strips cookies, so a reload signs out. Owner's call: leave it, say so in
  the README.
- Owner decision: a new email account starts blank (no company, no demo rows); guests keep the demo.
- Fixed live: a code update on Streamlit Cloud re-imports the app's modules, and sign-in fell back to the
  local SQLite file. The connection pool is now kept in Streamlit's cache and handed back on every run.
- Sample 06/12 supplier prefix GDI → GRD: older Tesseract (CI, Streamlit Cloud) read the I before the slash as l.
- Owner to check on the live app: create an account, sign out, sign in (Claude doesn't type passwords there).
- Re-run the Muse Ember accuracy check (Settings → Model accuracy) on the new samples.
- Owner decisions on 2026-12-15: Google sign-in dropped; medium UI pass (pages wrap the existing views).

## Earlier
- Owner (done 2026-12-14): `OPENROUTER_API_KEY`, `DEMO_TODAY`, `AI_DAILY_LIMIT = "40"` and `SHOW_UNTESTED = "true"`
  are set in Streamlit Secrets.
- Live Accuracy tab, 2026-12-14: Muse Ember 1.1 passed (9/9 core, 12/13, 0 false approvals, 99% fields,
  7.5 s median) and is marked `passed_eval`. Nemotron scored 8/9 core (fails the bar; 20 s median). Both Gemma
  runs came after the day's free requests were used up, so every read fell back to the rules reader: their
  10/13 is the rules reader's score, not theirs.
- Owner: in Streamlit Secrets set `AI_DEFAULT_MODEL = "openrouter-muse-ember"` and remove `SHOW_UNTESTED`;
  reboot the app (Manage app → ⋮ → Reboot) so it runs the latest engine code.
- Owner, next day: re-test Gemma 4 31B, then Gemma 4 26B, as the first tests of the day (free requests reset at
  00:00 UTC). An evaluation where reads fell back must show the "not saved" warning; if it doesn't, the live app
  is still running old code.
- With keys: evaluate each AI model on the Accuracy tab, set `passed_eval` for those that pass, and add their
  rows to the README accuracy table.

## Notes
- Sample 12 (phone photo) gave HOLD with Tesseract 5.4: OCR read the GSTIN's "06" as "OB". GSTIN repair now
  tries alternative readings and keeps the one the checksum confirms, so it is REVIEW as the fixtures expect.
- `pipeline.run(..., fields_override=...)` injects known fields (tests and evaluation only).

- Interface lives in `ui/` (theme, components, picker, one module per tab); `app.py` only lays out the page.
- Streamlit upgraded to 1.68 (theme fonts, badges, horizontal layouts). Anthropic uses structured outputs,
  not forced tool use (Sonnet 5.5 rejects forced tool use).
- With Tesseract 5.4, OCR of sample 12 reads the invoice number as "DpOS/..." and the total as "71 ,980", so
  even a perfect AI reader disagrees with the rules reader there and the invoice goes to REVIEW (safe).

- Catalogue entries checked against provider docs on 2026-12-14 (`verified = true`, prices filled):
  Gemini 3.5 Flash-Lite, DeepSeek Flash (JSON mode, peak prices), GPT-6 Luna (OpenAI and via OpenRouter),
  Nemotron 3.5 Super VL (free, via OpenRouter). Gemini uses `response_json_schema` so every provider shares
  one schema. OpenAI-compatible servers that reject JSON Schema get one retry in JSON mode with the schema
  in the prompt. HTTP 402 (out of credit) counts as a quota error, like 429.

- Workspaces: `engine/workspace.py`. Store functions take the database path first; `pipeline.run` needs `db=`.
  `run_all.py` still uses one database (`data/runs.db`, or env `INVOICE_DB`).

- Compare mode: `engine/compare.py` (runs, majority highlighting) and `ui/compare.py`. One AI model against the
  rules reader is allowed too, so comparing works with a single key.

- Work queue: `engine/queue.py` + `ui/tabs/queue.py`. One transaction per action; an item can only be closed
  once, even if a form is submitted twice. Workspaces created before M5 get the new column on open.
- Tab labels stay fixed (no count in "Work queue"): Streamlit tracks the open tab by its label.

- Accuracy: `engine/evaluate.py` (CLI `python -m engine.evaluate --reader none|<model id>`) and the Accuracy tab.
  Evaluations are saved in `data/shared.db` and feed the picker's "Tested n/13" badges. After a model scores
  9/9 core and 0 false approvals, set its `passed_eval` date in `config/models.toml` so visitors see it.
- On this laptop (Tesseract 5.4) a perfect AI reader scores 12/13: OCR misreads sample 12's number and total,
  the cross-check sees a disagreement and sends it to REVIEW (safe). Other OCR builds may give 13/13.

- AI helpers: `engine/ai/assist.py`. They use the reader chosen in the picker; with None there is no AI
  anywhere (template email only, no suggestion). A PO is suggested only when the missing PO is the one
  thing stopping an invoice, and Accept suggestion re-runs the PO and amount checks before approving.
  Helper calls count against the daily AI limit. The Accuracy tab scores them as extra checks.

- Dashboard figures: `engine/kpis.py`. "Value approved" is rule approvals plus what people approved in the
  work queue (partial approvals at their amount). "Blocked by HOLD" leaves out released holds. "Hours saved"
  counts auto-approvals only, times the sidebar's minutes per invoice (default 6, an assumption).
- How it works tab: `ui/tabs/how.py`. Its confidence table reads the factors from `engine/pipeline.py`, so
  the page can't drift from the engine. If a rule changes, update the `RULES` list there too.
- `DEMO_TODAY` (ISO date, env or secret) pins "today" for every run; an invalid value is ignored.
- README screenshot: `docs/process.png` (sample 07 at 1440 px wide).

- Final review fixes: an AI reply with an empty line description or tax type no longer crashes a run, and any
  unexpected error shows a plain message (nothing approved). Any provider failure becomes a read error (the
  rules reader takes over). The work queue refuses to approve or release an invoice already in the ledger
  from another run. An evaluation where the AI fell back is not saved as that model's score. A bad
  `models.toml` block is skipped and logged instead of crashing. Reset forgets AI drafts and suggestions. The
  email fact check also catches figures written as bare digits. Remembered OCR scans stay under 64 MB.
- Claude: `max_tokens` is 16000 because Haiku 5.5 and Sonnet 5.5 think by default and thinking counts against
  it; a reply cut off at the limit, or declined, is a read error instead of a wasted repair round.

- Free models (OpenRouter, checked on openrouter.ai 2026-12-14): Muse Ember 1.1 and Nemotron 3.5 Super VL use
  JSON Schema; Gemma 4 31B and 26B A4B use JSON mode (schema in the prompt). All route only to endpoints that
  honour the format (`require_parameters`). The paid "GPT-6 Luna via OpenRouter" entry is switched off so the
  OpenRouter key only unlocks free models. Free use is one shared limit per OpenRouter account: 20 requests a
  minute, 50 a day (1,000 once $10 of credit has ever been bought); `AI_DAILY_LIMIT = "40"` keeps the app under it.
  Nemotron's host trains on inputs; Muse Ember's and Gemma's hosts keep logs.

## Deploy steps for the owner (Streamlit Community Cloud)
Done: the app is live at https://goodinvoice.streamlit.app (deployed without Advanced settings; it runs fine on
Community Cloud's default Python). Every push to `main` redeploys it. Steps kept for a fresh deploy:
1. share.streamlit.io → sign in with the TarunAbrol GitHub account → **Create app** → repo
   `TarunAbrol/invoice-to-decision`, branch `main`, main file `app.py`, subdomain `invoice-to-decision`.
2. **Advanced settings**: choose **Python 3.12** (Community Cloud defaults to a newer Python; the version
   can't be changed after deploying without redeploying), and paste the secrets as TOML:
   `ANTHROPIC_API_KEY`, optional `GEMINI_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`,
   `AI_DEFAULT_MODEL = "claude-haiku"`, `AI_DAILY_LIMIT = "200"`, `DEMO_TODAY = "2026-12-12"`, optional
   `UPLOAD_PASSCODE`.
3. Deploy. If the build fails at the apt step, empty `packages.txt` temporarily (scans then need an AI reader).
4. On the live app: Accuracy tab → evaluate each model with a key; for each that scores 9/9 core and 0 false
   approvals, set its `passed_eval` date in `config/models.toml` and push (visitors only see tested models).
5. Process 01 → 13 on a fresh workspace and resolve one queue item.

## Open questions for the owner
- Which AI keys will be available (Anthropic at minimum)?
