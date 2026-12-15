-- The company's AP mailbox: where vendors send invoices. The company sets it to forward them to the account's
-- address on the app's mailbox; the app shows how, naming this address. An account reads and changes its own.

alter table goodinvoice.accounts add column ap_email text not null default '';
grant select (ap_email), update (ap_email) on goodinvoice.accounts to authenticated;
