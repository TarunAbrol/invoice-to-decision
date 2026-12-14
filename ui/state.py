"""The visitor's workspace, taken from the page URL (?ws=...).

A missing or malformed id (someone edited the link) gets a fresh workspace instead, and the URL is updated
so a refresh keeps the same one and the link can be shared to show your runs.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from engine import workspace


def workspace_id() -> str:
    ws_id = st.query_params.get("ws")
    if not workspace.valid_id(ws_id):
        ws_id = workspace.new_id()
        st.query_params["ws"] = ws_id
    if not st.session_state.get("workspaces_cleaned"):  # once per visit: drop workspaces unused for 7 days
        workspace.cleanup(max_age_days=7)
        st.session_state["workspaces_cleaned"] = True
    return ws_id


def workspace_db() -> Path:
    """This visitor's database, seeded on first use."""
    return workspace.open_workspace(workspace_id())
