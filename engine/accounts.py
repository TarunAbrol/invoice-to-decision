"""Accounts and their sign-in sessions.

Two kinds of account: a guest (Try the demo, no sign-up) and an email account (Supabase Auth checks the password;
this table only remembers which Supabase user it is). A session is a random 32-byte token in the browser's
cookie. Only its SHA-256 is stored, so someone who reads the database still can't sign in as anyone.

These tables are server-only in Supabase (no access for accounts themselves); locally they live in shared.db.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from . import shared

SESSION_DAYS = 30
MAX_TOKEN_LENGTH = 100     # ours are 43 characters; anything far longer is not one of ours
ACCOUNT_COLUMNS = "id, kind, email, display_name"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_guest() -> tuple[dict, str]:
    """A new guest account and a session for it: (account, cookie token)."""
    now = _now().isoformat()
    with shared.connect() as c:
        account = c.execute(f"INSERT INTO accounts (kind, display_name, created_at, last_seen_at) "
                            f"VALUES ('guest', 'Guest', ?, ?) RETURNING {ACCOUNT_COLUMNS}", (now, now)).fetchone()
    return account, create_session(account["id"])


def password_account(auth_user_id: str, email: str, guest_id: str | None = None) -> dict:
    """The account of a Supabase Auth user, made the first time they sign in. A guest who creates an account
    keeps their work: pass guest_id and that guest account becomes this one. A new account starts blank: no
    company and none of the demo company's suppliers, POs or invoices, until it sets up its own in Settings."""
    now = _now().isoformat()
    with shared.connect() as c:
        if guest_id:
            upgraded = c.execute(f"UPDATE accounts SET kind = 'password', auth_user_id = ?, email = ?, display_name = ?, "
                                 f"last_seen_at = ? WHERE id = ? AND kind = 'guest' RETURNING {ACCOUNT_COLUMNS}",
                                 (auth_user_id, email, email, now, guest_id)).fetchone()
            if upgraded:
                return upgraded
        # uses_own_data hides the demo rows from the start; signing in again changes nothing but last_seen_at
        return c.execute(f"INSERT INTO accounts (kind, auth_user_id, email, display_name, created_at, last_seen_at, "
                         f"company_name, company_gstin, company_state, uses_own_data) "
                         f"VALUES ('password', ?, ?, ?, ?, ?, '', '', '', TRUE) ON CONFLICT (auth_user_id) DO UPDATE SET "
                         f"last_seen_at = excluded.last_seen_at RETURNING {ACCOUNT_COLUMNS}",
                         (auth_user_id, email, email, now, now)).fetchone()


def create_session(account_id: str) -> str:
    """A new session for the account. Returns the token for the cookie; only its hash is kept."""
    token = secrets.token_urlsafe(32)
    now = _now()
    with shared.connect() as c:
        c.execute("INSERT INTO sessions (token_hash, account_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                  (_hash(token), account_id, now.isoformat(), (now + timedelta(days=SESSION_DAYS)).isoformat()))
    return token


def account_for_token(token: str | None, now: datetime | None = None) -> dict | None:
    """The account a cookie token signs in, or None if it is unknown, revoked or expired."""
    # anything that can't be one of our tokens is refused before touching the database
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    now = now or _now()
    with shared.connect() as c:
        row = c.execute("SELECT a.id, a.kind, a.email, a.display_name, s.expires_at FROM sessions s "
                        "JOIN accounts a ON a.id = s.account_id WHERE s.token_hash = ?", (_hash(token),)).fetchone()
        if not row:
            return None
        # an old cookie stops working after SESSION_DAYS, so a forgotten shared computer doesn't stay signed in
        if datetime.fromisoformat(row["expires_at"]) <= now:
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
            return None
        c.execute("UPDATE accounts SET last_seen_at = ? WHERE id = ?", (now.isoformat(), row["id"]))
    return {k: row[k] for k in ("id", "kind", "email", "display_name")}


def revoke(token: str | None) -> None:
    """Sign a session out for good: its cookie no longer works anywhere."""
    if isinstance(token, str) and token:
        with shared.connect() as c:
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
