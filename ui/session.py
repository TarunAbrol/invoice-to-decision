"""What every page needs: the signed-in person's workspace, and the settings they chose for this visit."""
from __future__ import annotations

import streamlit as st

from engine import kpis
from engine.config import Policy

from . import auth

DEFAULT_PACE = 0.35      # seconds per stage in the live view, so a viewer can follow along


def workspace():
    """Where this person's data lives (a local SQLite file, or their Supabase account)."""
    return auth.gate().workspace


def policy() -> Policy:
    return st.session_state.get("policy") or Policy()


def pace() -> float:
    return st.session_state.get("pace", DEFAULT_PACE)


def minutes_per_invoice() -> float:
    return st.session_state.get("minutes_per_invoice", float(kpis.MINUTES_PER_INVOICE))


def forget_last_run() -> None:
    """Drop the result shown on the Process page (after a reset or a data switch it may no longer exist)."""
    st.session_state.pop("last", None)
