"""Insights: how much was decided automatically, why the rest wasn't, and where the time went."""
from ui import session
from ui.tabs import dashboard

dashboard.render(session.workspace(), session.minutes_per_invoice(), session.policy())
