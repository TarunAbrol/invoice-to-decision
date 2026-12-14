"""Settings and secrets. Environment variables first, then Streamlit secrets (how Streamlit Cloud passes them).

Keys are only ever read here, never written, printed or logged.
"""
from __future__ import annotations

import os
from datetime import date


def _from_streamlit_secrets(name: str) -> str | None:
    try:
        import streamlit as st

        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:  # no secrets file, or not running inside Streamlit
        pass
    return None


def get_setting(name: str, default: str | None = None) -> str | None:
    """A setting or key by name: environment variable, else Streamlit secret, else default."""
    value = os.environ.get(name)
    if value:
        return value
    return _from_streamlit_secrets(name) or default


def demo_today() -> date | None:
    """DEMO_TODAY (an ISO date such as 2026-12-12) pins "today" for the rules, so the sample invoices don't age
    out of the invoice-date check on a long-running demo. Anything that isn't an ISO date is ignored."""
    try:
        return date.fromisoformat((get_setting("DEMO_TODAY") or "").strip())
    except ValueError:
        return None


def get_flag(name: str) -> bool:
    """True when a setting is 'true', '1' or 'yes'."""
    return (get_setting(name, "") or "").strip().lower() in ("true", "1", "yes")
