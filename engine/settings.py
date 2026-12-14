"""Settings and secrets. Environment variables first, then Streamlit secrets (how Streamlit Cloud passes them).

Keys are only ever read here, never written, printed or logged.
"""
from __future__ import annotations

import os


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


def get_flag(name: str) -> bool:
    """True when a setting is 'true', '1' or 'yes'."""
    return (get_setting(name, "") or "").strip().lower() in ("true", "1", "yes")
