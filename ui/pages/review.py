"""Review: invoices waiting for a person (on hold, to review, sent back to the supplier)."""
from ui import session
from ui.tabs import queue

queue.render(session.workspace(), session.policy())
