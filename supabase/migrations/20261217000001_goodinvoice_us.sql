-- Round 4a: the US demo company (SPEC section 16).
-- Suppliers carry an EIN and an ABA routing number instead of a GSTIN and an IFSC code, and a US state.
alter table goodinvoice.vendors rename column gstin to tax_id;
alter table goodinvoice.vendors rename column ifsc to routing_number;
alter table goodinvoice.vendors rename column state_code to state;

-- Invoices are checked against the company's name only: its GSTIN and state code go (with their grants).
alter table goodinvoice.accounts drop column company_gstin;
alter table goodinvoice.accounts drop column company_state;
alter table goodinvoice.accounts alter column company_name set default 'Wide World Importers';

-- The shared demo rows (tenant_id NULL) are replaced by the app when it starts (engine/pg_seed.py), because
-- their suppliers no longer match the bundled US data.
