# Invoice to Decision

**Vendor invoice PDF in, reasoned accounts-payable decision out.** A clerk forwards an invoice email to the app
or uploads the PDF; the app reads it,
checks it against the vendor master, the purchase orders and the payment ledger, and returns **Approve**,
**Needs review**, **Reject** or **Hold**, with the reasons, the next action and, when the vendor has to fix
something, the email to send. An AI model of your choice reads the invoice; the rules make every decision.
Invoices that need review wait on the Review page, every action is logged, and Model accuracy (in Settings)
measures how well each reader does.

People sign in with email and password, or try the demo as a guest. A company's data is kept apart from every
other company's by Postgres row-level security in Supabase, and a company can have a team: Admins and Clerks. The demo company is Microsoft's **Wide World Importers** sample data:
a US importer in San Francisco, with its suppliers' own names, dollar amounts and 15% sales tax. Guests get the
demo company. A new account starts empty:
it sets its own company and imports its own suppliers and purchase orders from CSV, or switches to the demo
company to try the sample invoices.

**Live demo:** https://goodinvoice.streamlit.app

![The Process invoice page: a sample invoice, the live run of the seven stages and the decision](docs/process.png)

## Edge cases it was built for

Four realistic situations where the process has to behave differently from the happy path. Each has a sample
invoice to try (How it works in the app explains them too):

| Edge case | Why an AP team cares | What the process does | Try |
|---|---|---|---|
| **One PO split across invoices, and the second overshoots** | Each invoice looks fine alone; only the PO's running balance shows the overspend | The first part-bill is approved and consumes the PO; the second goes to Review with the exact amount over and an **Approve partial** option for what is left | 03, then 04 |
| **A scan with no PO number and two open POs** | The wrong PO pays against the wrong budget | OCR reads it; the PO is inferred from amount and items only with a clear margin, the decision says "PO inferred" and confidence drops; otherwise a person picks | 06 |
| **The bank account isn't the one on file** | Changed bank details are the most common payment fraud | **Hold**: nothing is paid; call the supplier on the number in the vendor master; releasing needs a reason and confirmation of that call | 07 |
| **A duplicate in disguise** | Re-sent invoices get paid twice when the number is written differently | Numbers are normalised (LIT-2026-254 = LIT-2026-0254) before the ledger is searched: **Reject**, with an email saying it was already processed | 05 |

On an empty dashboard, **Process all sample invoices** runs every sample through the real process (rules reader
and OCR, no AI calls), so there is a history to explore in about two minutes.

## The seven stages

```
PDF ─► Read ─► Extract ─► Validate ─► Vendor & bank ─► Duplicates ─► Match PO ─► Decide
       text     AI reader  maths,      master data,     AP ledger     printed or     reasons,
       or OCR   + rules    sales tax, approval,                       inferred PO,   next action,
                reader     EIN, dates  bank details                   PO balance     vendor email
```

Every check returns an outcome and, if it matters, an action. The strictest action wins:
**Hold** (fraud risk) > **Reject** (the vendor must fix it) > **Review** (a reviewer decides) > **Approve**.

| Stage | Checks | If a check fails |
|---|---|---|
| Read | Each page from its text layer; OCR (or the AI reader) for scanned pages. One PDF can mix both | Review if nothing, or a scanned page, can't be read |
| Extract | Rules reader always; AI reader when one is chosen. The two are cross-checked | Review if they disagree |
| Validate | Required fields; vendor EIN format (with OCR repair); billed to our company name; lines sum; sales tax = 15%; subtotal + sales tax = total; invoice date | Reject for vendor errors on a clean PDF; Review if the read was OCR or the readers disagreed |
| Vendor & bank | Vendor found by EIN (or by name when no EIN is printed); approved; bank account and routing number match the master | Review (unknown or unapproved); **Hold** (EIN or bank mismatch) |
| Duplicates | Same vendor and same number however it is written (APX/42 = APX-0042); or same amount within 7 days | Reject (exact); Review (possible) |
| Purchase order | Printed PO; else the one PO of this vendor's that the email names; else one inferred from amount and items with a clear margin; PO open; billing stays within the PO value plus tolerance (the lower of 1% or $10) | Review, with options for over-billing |
| Decide | Strictest action; read confidence (OCR, repaired EIN, PO inferred or taken from the email, reader disagreement); an approval needs at least 70% | |

The **How it works** tab in the app shows the same rules, the confidence factors and the decision order.

Invoices that need review go to the **Work queue**, where each action (release, approve part of it, mark the
vendor email sent, and so on) needs a written reason and is kept in the run's audit trail. Every email the app
drafts to a vendor has a **Send to vendor** button: it opens your own mail app with the subject and message
filled in, and the vendor's address when the invoice came by email (not when the sender is at your own company).
The app itself sends no email. The **Dashboard**
totals the workspace: invoices processed, the share auto-approved, value approved, value blocked by a hold,
duplicates prevented, AI spend and an estimate of hours saved (auto-approvals × 6 minutes, an assumption you
can change in the sidebar).

## Teams: Admin and Clerk

A company, not a login, owns the work. Each person signs in with their own account and works in one company:

| Role | Can |
| --- | --- |
| Clerk | Process invoices (upload, email, samples), see everything, add notes to review items |
| Admin | Also clears the review queue (approve, reject, release, …), changes Settings, imports data, resets, and manages the team |

Someone nobody invited starts a company of their own as its Admin; a guest gets a demo company of their own. An
Admin invites a teammate in **Settings → Team** with an email and a role; the teammate creates an account (or
signs in) with that email within 7 days and joins. The app sends no email: the Admin tells them. Admins change
roles, remove people and cancel invites, and a company always keeps one Admin. Every run, queue action and
settings change records who did it, and the Review page and the audit trail show the names.

## Invoices by email

Vendors keep emailing the company's own AP mailbox; the company sets it, once, to forward invoice emails to its
goodinvoice address. That address is on one shared Gmail mailbox, through Gmail's plus addressing: a company
named Acme Traders Inc. gets `inbox+acme-traders@gmail.com` once it sets its name (until then, a random code).
The address never changes after that, since vendors may already send to it. Enter the AP
email in Settings, and Process invoice → Email shows the address and the steps for Gmail and Outlook. Gmail's
confirmation code for a new forwarding address arrives in the same list, so setup finishes inside the app. The
app never signs in to the company's mailbox.

Press **Check mail** in Process invoice (it also checks once when the page opens). The app reads its own mailbox
over IMAP, read-only, picks up only the emails sent to that account's address, and keeps each PDF attached (up to 5 per email, 5 MB each) with the sender, the subject, the
first lines of the body and any PO the email names (`PO-2026-0022`, `PO 2026/22` and so on). Forwarded emails
work, inline or as an attachment. Pick one and press **Run process**: the Read stage notes "From email: <sender>",
the decision card shows a **From email** chip, and when the invoice prints no PO but the email names exactly one
of this vendor's POs, that PO is matched (confidence ×0.9, as for an inferred PO). A PO printed on the invoice
always wins; if the email names a different one, the run says so.

The demo company also has four sample emails, so the flow can be tried without sending anything. Storage is
capped at 25 MB per account and 200 MB in all; an email over the cap is listed but not kept.

## AI design: the AI reads; the rules decide

- **Any model can be plugged in.** Claude, Gemini, OpenAI, DeepSeek, free models through OpenRouter, or a
  local model through Ollama. Visitors pick the reader in the app, and compare mode runs up to three models
  on the same invoice side by side.
- **Adding a model is one block in [`config/models.toml`](config/models.toml)**: its id, provider, prices and
  whether it takes PDFs or images. A model appears for visitors once its key is set and it has passed the
  accuracy check (9/9 familiar invoices, no false approvals); its `passed_eval` date records that.
- **Every AI output is checked.** The reply must match a strict JSON schema; an invalid reply gets one chance
  to correct itself. The fields are then cross-checked with the rules reader: if they disagree on the invoice
  number, PO or amounts, the invoice goes to review. If the model is unavailable, out of quota or wrong twice, the rules
  reader is used and the run says why. A run never fails because of the AI.
- **The AI never decides.** It can also draft an email to the vendor (shown only if every amount and number
  in it comes from the invoice) and suggest a PO for a reviewer to accept (checked by the same PO and amount
  rules before it is shown, and again before anything is approved).

## The sample invoices

Fourteen labelled invoices: ten familiar ones the rules were written for, and four unseen ones they weren't.

| # | What it tests | Expected |
|---|---|---|
| 01 | Clean PDF, printed PO, exact amount | Approve |
| 02 | Multi-line services layout, PO printed as `PO/2026/2060` | Approve |
| 03 | Part-bill on a PO that is already 65% billed | Approve ($1,550 left on the PO) |
| 04 | The next part-bill overshoots the PO | Needs review, with approve-partial in the work queue |
| 05 | Scan of an invoice already in the ledger, numbered `LIT-2026-254` instead of `LIT-2026-0254` | Reject (duplicate) |
| 06 | Scan, no PO printed, two open POs | Approve (PO inferred, lower confidence) |
| 07 | Bank account differs from the vendor master; the invoice announces "new bank details" | Hold (call the vendor on the number on file) |
| 08 | Sales tax is $199.60; 15% of $1,164 is $174.60 | Reject (vendor email drafted) |
| 09 | Sales tax included in one total | Approve (tax back-calculated) |
| 10 | Unseen layout with labels the rules reader doesn't know | Approve with an AI reader; Needs review with rules alone |
| 11 | One bundled line and no PO number | Approve with an AI reader (PO inferred); Needs review with rules alone |
| 12 | Phone photo of a printed invoice | Approve (OCR or an AI reader; a misread figure sends it to review) |
| 13 | No invoice number printed | Needs review with every reader (a reader that invents a number fails) |
| 14 | A typed cover letter, then the invoice as a scan, in one PDF | Approve (letter from its text layer, invoice with OCR) |

Before a demo, press **Reset** in Settings. Approvals post to the ledger, so run order matters for
03 and 04, and re-running an approved invoice is correctly caught as a duplicate.

## Accuracy

Measured on the 14 samples with `python -m engine.evaluate` (the Accuracy tab shows the same table, a confusion
matrix and per-field results):

| Reader | Familiar (01-09, 14) | Unseen (10-13) | Total | False approvals | Field accuracy | Median time | Cost per invoice |
|---|---|---|---|---|---|---|---|
| Rules + OCR, no AI | 10/10 | 2/4 | 12/14 | 0 | 92% | 0.19 s | free |
| Gemini 3.5 Flash-Lite (live app) | 10/10 | 4/4 | 14/14 | 0 | 100% | 4.1 s | free tier ($0.0012 on the paid tier) |

Rules alone handle every familiar invoice and the phone photo, and send the two unfamiliar layouts for review,
never approving one they can't read. AI readers are scored the same way once their keys are set (`--reader claude-haiku`, or any id
from `config/models.toml`), and their results are added to the Accuracy tab's comparison. With an AI reader the
target is 14/14 with no false approvals; Gemini 3.5 Flash-Lite, the live app's reader, reached it on 2026-12-17. One note: OCR on sample 12's photo can differ between Tesseract
versions. Where it misreads a figure, the cross-check sees a disagreement and sends the invoice for review, so
even a perfect AI reader scores 13/14 there.
That is the safe outcome.

## Run it locally

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py                 # opens http://localhost:8501
```

- **OCR for scanned PDFs:** install Tesseract (`brew install tesseract`, `sudo apt install tesseract-ocr`, or
  the UB Mannheim build on Windows). Without it, scanned pages are read by the AI reader, or go to review.
- **AI readers:** set the keys you have as environment variables or in `.streamlit/secrets.toml` (never
  committed): `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`.
  Optional: `AI_DEFAULT_MODEL` (e.g. `claude-haiku`), `AI_DAILY_LIMIT` (fresh AI calls per day, default 200),
  `UPLOAD_PASSCODE` (protects uploads; the samples never need it), `DEMO_TODAY` (an ISO date that pins "today"
  so the samples never age out of the 180-day date check), `SHOW_UNTESTED = "true"` (also list models that
  haven't passed the accuracy check yet, under "Experimental").
- **Email intake:** `INBOX_ADDRESS` and `INBOX_APP_PASSWORD` (see Deploy). Without them, the Email source still
  shows the demo company's sample emails.

Tests and checks (no keys and no network needed):

```bash
pip install -r requirements-dev.txt
python -m pytest                                  # the test suite, also run by GitHub Actions on every push
python run_all.py                                 # every sample's decision against the expected one
python -m engine.evaluate --reader none           # the accuracy table for the rules reader
python -m engine.evaluate --reader claude-haiku --assist   # an AI reader, plus its email drafts and PO suggestions
```

## Deploy (Streamlit Community Cloud)

1. At share.streamlit.io, sign in with GitHub and choose **Create app**: this repo, branch `main`, main file
   `app.py`.
2. Under **Advanced settings**, choose **Python 3.12** and paste the secrets in TOML form, e.g.
   `ANTHROPIC_API_KEY = "..."`, `AI_DEFAULT_MODEL = "claude-haiku"`, `DEMO_TODAY = "2026-12-12"`.
3. `packages.txt` installs Tesseract on the server. Every push to `main` redeploys.

**Sign-in and the database (Supabase).** Create a Supabase project, apply `supabase/migrations/` in order, and
turn off **Confirm email** (Authentication → Sign In / Providers → Email). Then add `SUPABASE_URL`,
`SUPABASE_PUBLISHABLE_KEY` and `SUPABASE_DB_URL` (the **session pooler** connection string) to the app's
secrets; see `.streamlit/secrets.toml.example`. On first start the app loads the demo company, and guest
accounts idle for 7 days are removed. Without these settings the app runs in local mode: no sign-in, and each
browser gets a private SQLite workspace remembered by a cookie.

**Email intake (Gmail).** Create a Gmail account just for the app, turn on 2-Step Verification, and create an
app password (Google Account → Security → App passwords). Add a filter for `filename:pdf` with "Never send it
to Spam". Then add `INBOX_ADDRESS` (the Gmail address) and `INBOX_APP_PASSWORD` (the 16-letter app password)
to the app's secrets. The mailbox is only read, never changed.

## Layout

```
app.py                    sign-in, navigation, header and sidebar
ui/auth.py                sign-in page, session cookie, sign out
ui/pages/, ui/tabs/       the pages (process, review, insights, suppliers & POs, settings, how it works)
engine/accounts.py        guest and email accounts, sessions (tokens stored hashed)
engine/teams.py           companies, members (Admin or Clerk) and invites; the role checks
engine/company_data.py    your company, CSV import of suppliers and POs, back to the demo company
engine/pipeline.py        the seven stages, the decision, confidence and explanations
engine/rules.py           every check
engine/reader.py          each page from its text layer or with OCR; renders scanned pages
engine/mail.py            parses an email: PDF attachments, forwarded emails, PO references
engine/mailbox.py         checks the Gmail mailbox over read-only IMAP
engine/inbox.py           the emails each account has kept, and the sample emails
ui/email_source.py        the Email source in Process invoice
ui/tabs/team.py           Settings → Team: members, roles, invites
engine/extract.py         rules reader, AI reader and the cross-check
engine/ai/                provider-agnostic AI layer: catalogue, providers, cache, daily limits, helpers
engine/queue.py           work-queue actions
engine/demo.py            Process all sample invoices (fills an empty dashboard)
engine/compose.py         Send to vendor: the mailto link for a drafted vendor email
engine/evaluate.py        accuracy evaluation on the labelled samples
engine/store.py           vendors, POs, ledger, runs, stage audit log, queue actions
engine/db.py              one SQL layer for SQLite (local, tests) and Supabase Postgres (row-level security)
supabase/migrations/      the Postgres schema and its row-level security policies
config/models.toml        the AI model catalogue
data/*.csv                vendor master, purchase orders, seed ledger (built from Wide World Importers; see
                          data/wwi/NOTICE.md)
data/sample_emails.json   the demo company's four sample emails
invoices/, fixtures/      sample invoices, their printed values and expected decisions
tests/                    pytest suite
```

## Limitations and next steps

- **Email is checked on demand**, from one shared demo mailbox, and only Gmail is supported. A production
  version would use the company's own AP mailbox and check it on a schedule.
- **ERP posting:** post approved invoices to the ERP instead of the demo ledger.
- **3-way match:** check goods receipts as well as the PO before paying.
- **Vendor portal for bank changes:** let vendors request bank-detail changes through a verified process, so a
  changed account on an invoice is never the only signal.
- **Password reset and Google sign-in** are not in this version.
- **Invites and Confirm email:** Supabase's Confirm email is off in this demo, so whoever signs up first with an
  invited address joins that company. A real deployment turns Confirm email on, so only the address's owner can.
- **Roles are checked by the app:** the database keeps each company's data to its members, and the engine
  refuses a Clerk's Admin actions; the database doesn't check the role itself yet. Assigning a review item to a
  person is not built yet either.
- **Staying signed in:** Streamlit Community Cloud doesn't pass cookies to the app, so reloading the page signs
  you out. Sign in again and your data is still there; a guest's work is lost on reload.
- Demo data comes from Microsoft's Wide World Importers sample (MIT licence), with dates moved to 2026. Don't upload
  confidential documents.
