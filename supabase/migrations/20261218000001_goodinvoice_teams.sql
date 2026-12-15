-- goodinvoice: companies with members and invites (SPEC 17).
--
-- A company owns the work. Each login is a member of exactly one company, as an Admin or a Clerk, and an Admin
-- invites teammates by email. The profile (name, AP email, demo switch, mailbox code) moves from accounts to
-- companies. Every existing account becomes a company with the same id, with the account as its Admin, so
-- tenant_id on every row now names the company and no row moves.
--
-- Row-level security keeps each company's rows to its members: goodinvoice.my_company() is the signed-in
-- person's company. The app checks the role (Admin or Clerk) before each change; members and invites are the
-- server's, like sessions.

-- ---------- companies, members and invites ----------
create table goodinvoice.companies (
  id uuid primary key default gen_random_uuid(),
  name text not null default '',
  ap_email text not null default '',
  uses_own_data boolean not null default false,
  inbox_code text not null unique default left(replace(gen_random_uuid()::text, '-', ''), 12),
  created_at timestamptz,
  updated_by text,                           -- the member who last changed the profile
  updated_at timestamptz
);

create table goodinvoice.members (
  account_id uuid primary key references goodinvoice.accounts (id) on delete cascade,   -- one company per login
  company_id uuid not null references goodinvoice.companies (id) on delete cascade,
  role text not null check (role in ('admin', 'clerk')),
  added_at timestamptz
);
create index members_company_id_idx on goodinvoice.members (company_id);

create table goodinvoice.invites (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references goodinvoice.companies (id) on delete cascade,
  email text not null,                       -- lower case; joins when this email signs up or signs in
  role text not null check (role in ('admin', 'clerk')),
  invited_by text,
  created_at timestamptz,
  expires_at timestamptz,                    -- 7 days after it was sent
  unique (company_id, email)
);
create index invites_email_idx on goodinvoice.invites (email);

-- every account so far becomes a company of its own, with the same id, and is its Admin
insert into goodinvoice.companies (id, name, ap_email, uses_own_data, inbox_code, created_at)
  select id, company_name, ap_email, uses_own_data, inbox_code, created_at from goodinvoice.accounts;
insert into goodinvoice.members (account_id, company_id, role, added_at)
  select id, id, 'admin', created_at from goodinvoice.accounts;

-- ---------- the signed-in person's company ----------
create function goodinvoice.my_company()
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select m.company_id from goodinvoice.members m where m.account_id = (select auth.uid())
$$;
revoke execute on function goodinvoice.my_company() from public;
grant execute on function goodinvoice.my_company() to authenticated;

-- the demo rows (tenant_id NULL) are shown to a company that hasn't switched to its own data
create or replace function goodinvoice.sees_demo()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    (select not c.uses_own_data from goodinvoice.companies c where c.id = (select goodinvoice.my_company())),
    false)
$$;

-- ---------- tenant_id now names the company ----------
alter table goodinvoice.vendors drop constraint vendors_tenant_id_fkey,
  add constraint vendors_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id) on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();
alter table goodinvoice.purchase_orders drop constraint purchase_orders_tenant_id_fkey,
  add constraint purchase_orders_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id)
    on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();
alter table goodinvoice.po_lines drop constraint po_lines_tenant_id_fkey,
  add constraint po_lines_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id) on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();
alter table goodinvoice.ledger drop constraint ledger_tenant_id_fkey,
  add constraint ledger_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id) on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();
alter table goodinvoice.runs drop constraint runs_tenant_id_fkey,
  add constraint runs_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id) on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();
alter table goodinvoice.stages drop constraint stages_tenant_id_fkey,
  add constraint stages_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id) on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();
alter table goodinvoice.resolutions drop constraint resolutions_tenant_id_fkey,
  add constraint resolutions_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id)
    on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();
alter table goodinvoice.inbox drop constraint inbox_tenant_id_fkey,
  add constraint inbox_tenant_id_fkey foreign key (tenant_id) references goodinvoice.companies (id) on delete cascade,
  alter column tenant_id set default goodinvoice.my_company();

-- ---------- who did what ----------
alter table goodinvoice.runs add column actor_name text;           -- who processed the invoice
alter table goodinvoice.resolutions add column actor_name text;    -- who acted on the queue item

-- ---------- each company's rows are its members' ----------
drop policy vendors_select on goodinvoice.vendors;
drop policy vendors_insert on goodinvoice.vendors;
drop policy vendors_update on goodinvoice.vendors;
drop policy vendors_delete on goodinvoice.vendors;
create policy vendors_select on goodinvoice.vendors
  for select to authenticated
  using (tenant_id = (select goodinvoice.my_company()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy vendors_insert on goodinvoice.vendors
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy vendors_update on goodinvoice.vendors
  for update to authenticated using (tenant_id = (select goodinvoice.my_company()))
  with check (tenant_id = (select goodinvoice.my_company()));
create policy vendors_delete on goodinvoice.vendors
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

drop policy purchase_orders_select on goodinvoice.purchase_orders;
drop policy purchase_orders_insert on goodinvoice.purchase_orders;
drop policy purchase_orders_update on goodinvoice.purchase_orders;
drop policy purchase_orders_delete on goodinvoice.purchase_orders;
create policy purchase_orders_select on goodinvoice.purchase_orders
  for select to authenticated
  using (tenant_id = (select goodinvoice.my_company()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy purchase_orders_insert on goodinvoice.purchase_orders
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy purchase_orders_update on goodinvoice.purchase_orders
  for update to authenticated using (tenant_id = (select goodinvoice.my_company()))
  with check (tenant_id = (select goodinvoice.my_company()));
create policy purchase_orders_delete on goodinvoice.purchase_orders
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

drop policy po_lines_select on goodinvoice.po_lines;
drop policy po_lines_insert on goodinvoice.po_lines;
drop policy po_lines_update on goodinvoice.po_lines;
drop policy po_lines_delete on goodinvoice.po_lines;
create policy po_lines_select on goodinvoice.po_lines
  for select to authenticated
  using (tenant_id = (select goodinvoice.my_company()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy po_lines_insert on goodinvoice.po_lines
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy po_lines_update on goodinvoice.po_lines
  for update to authenticated using (tenant_id = (select goodinvoice.my_company()))
  with check (tenant_id = (select goodinvoice.my_company()));
create policy po_lines_delete on goodinvoice.po_lines
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

drop policy ledger_select on goodinvoice.ledger;
drop policy ledger_insert on goodinvoice.ledger;
drop policy ledger_update on goodinvoice.ledger;
drop policy ledger_delete on goodinvoice.ledger;
create policy ledger_select on goodinvoice.ledger
  for select to authenticated
  using (tenant_id = (select goodinvoice.my_company()) or (tenant_id is null and (select goodinvoice.sees_demo())));
create policy ledger_insert on goodinvoice.ledger
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy ledger_update on goodinvoice.ledger
  for update to authenticated using (tenant_id = (select goodinvoice.my_company()))
  with check (tenant_id = (select goodinvoice.my_company()));
create policy ledger_delete on goodinvoice.ledger
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

drop policy runs_select on goodinvoice.runs;
drop policy runs_insert on goodinvoice.runs;
drop policy runs_update on goodinvoice.runs;
drop policy runs_delete on goodinvoice.runs;
create policy runs_select on goodinvoice.runs
  for select to authenticated using (tenant_id = (select goodinvoice.my_company()));
create policy runs_insert on goodinvoice.runs
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy runs_update on goodinvoice.runs
  for update to authenticated using (tenant_id = (select goodinvoice.my_company()))
  with check (tenant_id = (select goodinvoice.my_company()));
create policy runs_delete on goodinvoice.runs
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

drop policy stages_select on goodinvoice.stages;
drop policy stages_insert on goodinvoice.stages;
drop policy stages_update on goodinvoice.stages;
drop policy stages_delete on goodinvoice.stages;
create policy stages_select on goodinvoice.stages
  for select to authenticated using (tenant_id = (select goodinvoice.my_company()));
create policy stages_insert on goodinvoice.stages
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy stages_update on goodinvoice.stages
  for update to authenticated using (tenant_id = (select goodinvoice.my_company()))
  with check (tenant_id = (select goodinvoice.my_company()));
create policy stages_delete on goodinvoice.stages
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

drop policy resolutions_select on goodinvoice.resolutions;
drop policy resolutions_insert on goodinvoice.resolutions;
drop policy resolutions_update on goodinvoice.resolutions;
drop policy resolutions_delete on goodinvoice.resolutions;
create policy resolutions_select on goodinvoice.resolutions
  for select to authenticated using (tenant_id = (select goodinvoice.my_company()));
create policy resolutions_insert on goodinvoice.resolutions
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy resolutions_update on goodinvoice.resolutions
  for update to authenticated using (tenant_id = (select goodinvoice.my_company()))
  with check (tenant_id = (select goodinvoice.my_company()));
create policy resolutions_delete on goodinvoice.resolutions
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

drop policy inbox_select on goodinvoice.inbox;
drop policy inbox_insert on goodinvoice.inbox;
drop policy inbox_delete on goodinvoice.inbox;
create policy inbox_select on goodinvoice.inbox
  for select to authenticated using (tenant_id = (select goodinvoice.my_company()));
create policy inbox_insert on goodinvoice.inbox
  for insert to authenticated with check (tenant_id = (select goodinvoice.my_company()));
create policy inbox_delete on goodinvoice.inbox
  for delete to authenticated using (tenant_id = (select goodinvoice.my_company()));

-- ---------- a member reads and changes their own company's profile, never its mailbox code ----------
alter table goodinvoice.companies enable row level security;
grant select (id, name, ap_email, uses_own_data, inbox_code, updated_by, updated_at) on goodinvoice.companies
  to authenticated;
grant update (name, ap_email, uses_own_data, updated_by, updated_at) on goodinvoice.companies to authenticated;
create policy companies_select on goodinvoice.companies
  for select to authenticated using (id = (select goodinvoice.my_company()));
create policy companies_update on goodinvoice.companies
  for update to authenticated using (id = (select goodinvoice.my_company()))
  with check (id = (select goodinvoice.my_company()));

-- ---------- members and invites are the server's; accounts become the server's too ----------
alter table goodinvoice.members enable row level security;
alter table goodinvoice.invites enable row level security;

drop policy accounts_select on goodinvoice.accounts;
drop policy accounts_update on goodinvoice.accounts;
revoke select (id) on goodinvoice.accounts from authenticated;
alter table goodinvoice.accounts drop column company_name;
alter table goodinvoice.accounts drop column uses_own_data;
alter table goodinvoice.accounts drop column ap_email;
alter table goodinvoice.accounts drop column inbox_code;
