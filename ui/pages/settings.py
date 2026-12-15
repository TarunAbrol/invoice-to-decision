"""Settings: company, data, policy, model accuracy, reset and team."""
from ui import session
from ui.tabs import settings

settings.render(session.workspace(), session.person())
