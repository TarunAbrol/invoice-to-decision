-- Row-level security for goodinvoice.
--
-- The app's server runs each account's statements as role authenticated with auth.uid() = the account id.
-- An account reads its own rows, plus the shared demo company's rows (tenant_id NULL) while it uses the demo
-- company; it can add, change and delete only its own rows. In accounts it sees only its own row and can change
-- only its company profile. Tables without a policy (sessions and the shared AI and evaluation tables) are
-- closed to accounts: only the server's own role uses them.

-- Does the signed-in account use the demo company? (Reads only the caller's own account row.)
create function goodinvoice.sees_demo()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    (select not a.uses_own_data from goodinvoice.accounts a where a.id = (select auth.uid())),
    false)
$$;
revoke execute on function goodinvoice.sees_demo() from public;
grant execute on function goodinvoice.sees_demo() to authenticated;

grant usage on schema goodinvoice to authenticated;
grant select, insert, update, delete on goodinvoice.vendors, goodinvoice.purchase_orders, goodinvoice.po_lines,
  goodinvoice.ledger, goodinvoice.runs, goodinvoice.stages, goodinvoice.resolutions to authenticated;
grant usage on all sequences in schema goodinvoice to authenticated;

-- ---------- tables an account can see: demo rows plus its own ----------
alter table goodinvoice.vendors enable row level security;
create policy vendors_select on goodinvoice.vendors
  for select to authenticated
  using (tenant_id = (select auth.uid()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy vendors_insert on goodinvoice.vendors
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy vendors_update on goodinvoice.vendors
  for update to authenticated using (tenant_id = (select auth.uid())) with check (tenant_id = (select auth.uid()));
create policy vendors_delete on goodinvoice.vendors
  for delete to authenticated using (tenant_id = (select auth.uid()));

alter table goodinvoice.purchase_orders enable row level security;
create policy purchase_orders_select on goodinvoice.purchase_orders
  for select to authenticated
  using (tenant_id = (select auth.uid()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy purchase_orders_insert on goodinvoice.purchase_orders
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy purchase_orders_update on goodinvoice.purchase_orders
  for update to authenticated using (tenant_id = (select auth.uid())) with check (tenant_id = (select auth.uid()));
create policy purchase_orders_delete on goodinvoice.purchase_orders
  for delete to authenticated using (tenant_id = (select auth.uid()));

alter table goodinvoice.po_lines enable row level security;
create policy po_lines_select on goodinvoice.po_lines
  for select to authenticated
  using (tenant_id = (select auth.uid()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy po_lines_insert on goodinvoice.po_lines
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy po_lines_update on goodinvoice.po_lines
  for update to authenticated using (tenant_id = (select auth.uid())) with check (tenant_id = (select auth.uid()));
create policy po_lines_delete on goodinvoice.po_lines
  for delete to authenticated using (tenant_id = (select auth.uid()));

alter table goodinvoice.ledger enable row level security;
create policy ledger_select on goodinvoice.ledger
  for select to authenticated
  using (tenant_id = (select auth.uid()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy ledger_insert on goodinvoice.ledger
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy ledger_update on goodinvoice.ledger
  for update to authenticated using (tenant_id = (select auth.uid())) with check (tenant_id = (select auth.uid()));
create policy ledger_delete on goodinvoice.ledger
  for delete to authenticated using (tenant_id = (select auth.uid()));

-- ---------- tables that only ever hold an account's own rows ----------
alter table goodinvoice.runs enable row level security;
create policy runs_select on goodinvoice.runs
  for select to authenticated using (tenant_id = (select auth.uid()));
create policy runs_insert on goodinvoice.runs
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy runs_update on goodinvoice.runs
  for update to authenticated using (tenant_id = (select auth.uid())) with check (tenant_id = (select auth.uid()));
create policy runs_delete on goodinvoice.runs
  for delete to authenticated using (tenant_id = (select auth.uid()));

alter table goodinvoice.stages enable row level security;
create policy stages_select on goodinvoice.stages
  for select to authenticated using (tenant_id = (select auth.uid()));
create policy stages_insert on goodinvoice.stages
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy stages_update on goodinvoice.stages
  for update to authenticated using (tenant_id = (select auth.uid())) with check (tenant_id = (select auth.uid()));
create policy stages_delete on goodinvoice.stages
  for delete to authenticated using (tenant_id = (select auth.uid()));

alter table goodinvoice.resolutions enable row level security;
create policy resolutions_select on goodinvoice.resolutions
  for select to authenticated using (tenant_id = (select auth.uid()));
create policy resolutions_insert on goodinvoice.resolutions
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy resolutions_update on goodinvoice.resolutions
  for update to authenticated using (tenant_id = (select auth.uid())) with check (tenant_id = (select auth.uid()));
create policy resolutions_delete on goodinvoice.resolutions
  for delete to authenticated using (tenant_id = (select auth.uid()));

-- ---------- an account's own row: it can change its company profile, never how it signs in ----------
alter table goodinvoice.accounts enable row level security;
grant select (id, company_name, company_gstin, company_state, uses_own_data) on goodinvoice.accounts to authenticated;
grant update (company_name, company_gstin, company_state, uses_own_data) on goodinvoice.accounts to authenticated;
create policy accounts_select on goodinvoice.accounts
  for select to authenticated using (id = (select auth.uid()));
create policy accounts_update on goodinvoice.accounts
  for update to authenticated using (id = (select auth.uid())) with check (id = (select auth.uid()));

-- ---------- server only: row-level security on, no policy, so accounts get nothing ----------
alter table goodinvoice.sessions enable row level security;
alter table goodinvoice.ai_cache enable row level security;
alter table goodinvoice.ai_usage enable row level security;
alter table goodinvoice.ai_failures enable row level security;
alter table goodinvoice.eval_runs enable row level security;
