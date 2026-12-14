"""Suppliers & POs: the supplier master, purchase orders with what is billed, and the AP ledger."""
from ui import session
from ui.tabs import master

master.render(session.workspace())
