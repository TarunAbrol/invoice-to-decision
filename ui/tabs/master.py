"""Suppliers & POs: the supplier master, purchase orders with how much is billed, and the AP ledger."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from engine import store

from ..components import card_title


def render(db: Path) -> None:
    vendors_tab, po_tab, ledger_tab = st.tabs(["Suppliers", "Purchase orders", "AP ledger"])
    with vendors_tab, st.container(key="card-master-vendors"):
        card_title("Suppliers")
        st.caption("The only bank details the app will pay to. Changes never come from an invoice.")
        vendors = store.vendors(db)
        if not vendors:   # a new account: nothing to show until it imports its own
            st.info("No suppliers yet. Import yours in Settings.", icon=":material/upload_file:")
        else:
            st.dataframe(pd.DataFrame(vendors), hide_index=True, width="stretch", column_config={
                "vendor_id": "ID", "vendor_name": "Vendor", "gstin": "GSTIN", "city": "City", "state_code": "State",
                "bank_account": "Bank account", "ifsc": "IFSC", "approved": "Approved", "phone_on_file": "Phone on file",
                "payment_terms_days": st.column_config.NumberColumn("Terms (days)", format="%d")})
    with po_tab, st.container(key="card-master-pos"):
        card_title("Purchase orders")
        orders = store.purchase_orders(db)
        if not orders:
            st.info("No purchase orders yet. Import yours in Settings.", icon=":material/upload_file:")
        else:
            po = pd.DataFrame(orders)
            po["remaining"] = po["amount_ex_tax"] - po["invoiced_to_date"]
            po["billed_share"] = (po["invoiced_to_date"] / po["amount_ex_tax"]).clip(upper=1.0)
            st.dataframe(po, hide_index=True, width="stretch", column_config={
                "po_number": "PO", "vendor_id": "Vendor", "po_date": "Date", "description": "Description",
                "amount_ex_tax": st.column_config.NumberColumn("PO value (₹)", format="localized"),
                "status": "Status",
                "invoiced_to_date": st.column_config.NumberColumn("Billed (₹)", format="localized"),
                "remaining": st.column_config.NumberColumn("Remaining (₹)", format="localized"),
                "billed_share": st.column_config.ProgressColumn("Billed", format="percent", min_value=0, max_value=1)})
    with ledger_tab, st.container(key="card-master-ledger"):
        card_title("AP ledger (approved and paid)")
        ledger = store.ledger(db)
        if not ledger:
            st.info("No approved invoices yet. Each invoice the app approves is added here.")
        else:
            st.dataframe(pd.DataFrame(ledger), hide_index=True, width="stretch", column_config={
                "id": st.column_config.NumberColumn("#", format="%d", width="small"), "vendor_id": "Vendor",
                "invoice_number": "Invoice no.", "invoice_date": "Date", "po_number": "PO",
                "subtotal": st.column_config.NumberColumn("Taxable (₹)", format="localized"),
                "tax": st.column_config.NumberColumn("GST (₹)", format="localized"),
                "total": st.column_config.NumberColumn("Total (₹)", format="localized"),
                "status": "Status", "note": "Note", "source_run": st.column_config.NumberColumn("Run", format="%d")})
