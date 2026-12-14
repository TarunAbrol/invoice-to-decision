"""Process invoice: drop a PDF or pick a sample, watch the seven checks, get the decision."""
from ui import session
from ui.tabs import process

process.render(session.workspace(), session.policy(), session.pace())
