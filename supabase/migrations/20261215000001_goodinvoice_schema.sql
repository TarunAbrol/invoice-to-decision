-- goodinvoice: accounts, their sessions, each account's invoices and audit trail, and the shared demo company.
--
-- The schema is not exposed through Supabase's Data API: only the app's server connects, and it runs each
-- account's statements as that account (role authenticated, auth.uid() = the account id), so row-level
-- security (next migration) decides what every account sees.
--
-- Rows with tenant_id NULL are the demo company (Wide World Importers India), loaded by the app from its
-- bundled CSVs. Dates the engine writes are ISO text, as in its local SQLite workspaces; money is numeric.

create schema if not exists goodinvoice;

-- ---------- accounts and sessions (an account may read and edit only its own company profile) ----------
create table goodinvoice.accounts (
  id uuid primary key default gen_random_uuid(),
  kind text not null check (kind in ('guest', 'password', 'google')),
  auth_user_id uuid unique,                  -- Supabase Auth user, for email + password accounts
  google_sub text unique,                    -- Google's subject id, for Continue with Google
  email text,
  display_name text,
  company_name text not null default 'Wide World Importers India Pvt Ltd',
  company_gstin text not null default '29AAACW4127K1Z3',
  company_state text not null default '29',
  uses_own_data boolean not null default false,
  created_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now()
);
create index accounts_idle_guests_idx on goodinvoice.accounts (kind, last_seen_at);

create table goodinvoice.sessions (
  token_hash text primary key,               -- sha256 of the cookie value; the cookie itself is never stored
  account_id uuid not null references goodinvoice.accounts (id) on delete cascade,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null
);
create index sessions_account_id_idx on goodinvoice.sessions (account_id);

-- ---------- master data and ledger (demo rows, or an account's own) ----------
create table goodinvoice.vendors (
  id bigint generated always as identity primary key,
  tenant_id uuid default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  vendor_id text not null,
  vendor_name text,
  gstin text,
  city text,
  state_code text,
  bank_account text,
  ifsc text,
  approved text,
  phone_on_file text,
  payment_terms_days integer,
  category text,
  unique nulls not distinct (tenant_id, vendor_id)
);

create table goodinvoice.purchase_orders (
  id bigint generated always as identity primary key,
  tenant_id uuid default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  po_number text not null,
  vendor_id text,
  po_date text,
  description text,
  amount_ex_tax numeric(16, 2),
  status text,
  unique nulls not distinct (tenant_id, po_number)
);

create table goodinvoice.po_lines (
  id bigint generated always as identity primary key,
  tenant_id uuid default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  po_number text not null,
  line_no integer not null,
  item text,
  quantity integer,
  unit_price numeric(16, 2),
  amount numeric(16, 2),
  unique nulls not distinct (tenant_id, po_number, line_no)
);

create table goodinvoice.ledger (
  id bigint generated always as identity primary key,
  tenant_id uuid default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  vendor_id text,
  invoice_number text,
  invoice_date text,
  po_number text,
  subtotal numeric(16, 2),
  tax numeric(16, 2),
  total numeric(16, 2),
  status text,
  note text,
  source_run bigint                          -- the run that approved it; NULL for history loaded from CSV
);
create index ledger_tenant_po_idx on goodinvoice.ledger (tenant_id, po_number);

-- ---------- each account's runs and audit trail ----------
create table goodinvoice.runs (
  id bigint generated always as identity primary key,
  tenant_id uuid not null default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  started_at text,
  finished_at text,
  duration_ms integer,
  file_name text,
  file_hash text,
  decision text,
  vendor text,
  invoice_number text,
  total numeric(16, 2),
  po_number text,
  headline text,
  result_json text,
  ai_model text,
  ai_input_mode text,
  ai_input_tokens integer,
  ai_output_tokens integer,
  ai_cost_usd numeric(12, 6),
  ai_latency_ms integer,
  queue_status text not null default 'none'
);
create index runs_tenant_id_idx on goodinvoice.runs (tenant_id, id);
create index runs_file_hash_idx on goodinvoice.runs (tenant_id, file_hash);

create table goodinvoice.stages (
  id bigint generated always as identity primary key,
  tenant_id uuid not null default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  run_id bigint not null references goodinvoice.runs (id) on delete cascade,
  idx integer,
  name text,
  status text,
  started_at text,
  duration_ms integer,
  summary text,
  detail_json text
);
create index stages_run_id_idx on goodinvoice.stages (run_id);
create index stages_tenant_id_idx on goodinvoice.stages (tenant_id);

create table goodinvoice.resolutions (
  id bigint generated always as identity primary key,
  tenant_id uuid not null default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  run_id bigint not null references goodinvoice.runs (id) on delete cascade,
  action text,
  reason text,
  amount numeric(16, 2),
  created_at text
);
create index resolutions_run_id_idx on goodinvoice.resolutions (run_id);
create index resolutions_tenant_id_idx on goodinvoice.resolutions (tenant_id);

-- ---------- shared across accounts (server only) ----------
create table goodinvoice.ai_cache (
  file_hash text not null,
  model_id text not null,
  fields_json text,
  usage_json text,
  latency_ms integer,
  input_mode text,
  created_at text,
  primary key (file_hash, model_id)
);

create table goodinvoice.ai_usage (
  day text primary key,
  fresh_reads integer not null default 0
);

create table goodinvoice.ai_failures (
  day text not null,
  model_id text not null,
  quota_errors integer not null default 0,
  primary key (day, model_id)
);

create table goodinvoice.eval_runs (
  id bigint generated always as identity primary key,
  reader text,
  started_at text,
  summary_json text,
  results_json text
);
