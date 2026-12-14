"""The visitor's workspace in local mode (with Supabase, the workspace is the signed-in account instead).

The workspace id is kept for the browser session and in a cookie (gi_workspace) so a refresh keeps it; it never
appears in the URL. A cookie value that isn't exactly a workspace id is ignored, so it can never become part of a
file path.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from engine import workspace

COOKIE = "gi_workspace"
COOKIE_DAYS = 7          # unused workspaces are deleted after 7 days anyway


def workspace_from_cookies(cookies: dict) -> str | None:
    """The workspace id in the browser's cookie, if it is a well-formed one."""
    ws_id = cookies.get(COOKIE)
    return ws_id if workspace.valid_id(ws_id) else None


def workspace_id() -> str:
    ws_id = st.session_state.get("workspace_id")
    if not workspace.valid_id(ws_id):
        ws_id = workspace_from_cookies(_cookies()) or _new_workspace()
        st.session_state["workspace_id"] = ws_id
    if not st.session_state.get("workspaces_cleaned"):  # once per visit: drop workspaces unused for 7 days
        workspace.cleanup(max_age_days=COOKIE_DAYS)
        st.session_state["workspaces_cleaned"] = True
    return ws_id


def workspace_db() -> Path:
    """This visitor's database, seeded on first use."""
    return workspace.open_workspace(workspace_id())


def _cookies() -> dict:
    try:
        return dict(st.context.cookies)
    except Exception:   # no browser request to read (tests, scripts)
        return {}


def _new_workspace() -> str:
    """A fresh workspace id, remembered by the browser (ids are letters and digits only, safe in the script)."""
    ws_id = workspace.new_id()
    st.html(f"<script>document.cookie = '{COOKIE}={ws_id}; Max-Age={COOKIE_DAYS * 86400}; Path=/; Secure; "
            "SameSite=Lax';</script>", unsafe_allow_javascript=True)
    return ws_id
