-- Invoices by email: each account's own address on the app's mailbox, and the PDFs that arrived at it.
--
-- An account's address is the mailbox's with +inbox_code (Gmail plus addressing). The code is random, made with the
-- account; existing accounts get one each here. Accounts may read their code, never change it.
-- inbox holds one row per PDF of an email (part_no 1, 2, ...; 0 when the email had none), as received: an account
-- reads, adds and deletes only its own rows, and never changes one.

alter table goodinvoice.accounts
  add column inbox_code text not null unique default left(replace(gen_random_uuid()::text, '-', ''), 12);
grant select (inbox_code) on goodinvoice.accounts to authenticated;

create table goodinvoice.inbox (
  id bigint generated always as identity primary key,
  tenant_id uuid not null default auth.uid() references goodinvoice.accounts (id) on delete cascade,
  message_id text not null,                  -- Gmail's id for the email
  part_no integer not null,
  received_at text,
  sender text,
  subject text,
  body text,
  file_name text,
  pdf bytea,                                 -- NULL when not kept (see note)
  file_hash text,
  note text,                                 -- why it can't be processed: no PDF, too large, storage full
  po_refs text,                              -- PO numbers the email names, comma-separated
  unique (tenant_id, message_id, part_no)
);
create index inbox_tenant_received_idx on goodinvoice.inbox (tenant_id, received_at desc);

alter table goodinvoice.inbox enable row level security;
grant select, insert, delete on goodinvoice.inbox to authenticated;
grant usage on sequence goodinvoice.inbox_id_seq to authenticated;   -- as for the round-2 tables
create policy inbox_select on goodinvoice.inbox
  for select to authenticated using (tenant_id = (select auth.uid()));
create policy inbox_insert on goodinvoice.inbox
  for insert to authenticated with check (tenant_id = (select auth.uid()));
create policy inbox_delete on goodinvoice.inbox
  for delete to authenticated using (tenant_id = (select auth.uid()));
