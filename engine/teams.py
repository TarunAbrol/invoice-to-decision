"""Companies, their members and invites (SPEC 17).

A company owns the work: its suppliers, POs, ledger, runs and review queue, its name, AP email and goodinvoice
address. Each login works in exactly one company, as an Admin or a Clerk:

    Clerk  processes invoices (upload, email, samples), sees everything and adds notes to review items.
    Admin  also clears the review queue, changes Settings, imports data, and manages members and invites.

Someone nobody invited starts a company of their own as its Admin. An Admin invites a teammate by email with a
role; when that email signs up or signs in within 7 days, it joins the company. The app sends no email: the
Admin tells the teammate.

These tables are the server's (shared.py): in Supabase no account can read them directly. Every change here
checks the person's role as it is now in the database, not as an older screen remembers it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import db as database
from . import shared
from .config import BUYER

ROLES = ("admin", "clerk")
ROLE_LABELS = {"admin": "Admin", "clerk": "Clerk"}
INVITE_DAYS = 7
EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")
ONLY_ADMINS = "Only an Admin of this company can do that."


class NotAllowed(PermissionError):
    """The person's role (or company) doesn't allow this. The message says why, for the screen."""


@dataclass(frozen=True)
class Actor:
    """The person using the app, in their company."""
    account_id: str
    company_id: str
    role: str
    name: str
    kind: str = "password"        # guest or password

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def role_of(db) -> str:
    """admin or clerk: the role of the person working on this workspace. A local file is one person, an Admin."""
    return getattr(db, "role", "admin")


def require_admin(db, what: str) -> None:
    """Raise NotAllowed unless the person working on db is an Admin. what finishes "Only an Admin can ..."."""
    # the screens hide what a Clerk can't do; this stops it even if a screen showed it by mistake
    if role_of(db) != "admin":
        raise NotAllowed(f"Only an Admin can {what}.")


def who(db) -> str:
    """The name to record for something done on this workspace: the signed-in person, or You in a local file."""
    return (db.name if isinstance(db, database.Tenant) else "") or "You"


# ---------------- belonging to a company ----------------
def start_company(c, account_id: str, *, name: str = "", uses_own_data: bool = True) -> str:
    """A new company with this account as its Admin (leaving any company it was in). Returns the company id."""
    now = _now().isoformat()
    company_id = c.execute("INSERT INTO companies (name, uses_own_data, created_at) VALUES (?, ?, ?) RETURNING id",
                           (name, uses_own_data, now)).fetchone()["id"]
    c.execute("INSERT INTO members (account_id, company_id, role, added_at) VALUES (?, ?, 'admin', ?) "
              "ON CONFLICT (account_id) DO UPDATE SET company_id = excluded.company_id, role = 'admin', "
              "added_at = excluded.added_at", (account_id, company_id, now))
    return company_id


def _membership(c, account_id: str) -> dict | None:
    return c.execute("SELECT company_id, role FROM members WHERE account_id = ?", (account_id,)).fetchone()


def actor_for(account: dict) -> Actor:
    """The person signed in to this account, in their company. Someone with no company (new, or removed from
    theirs) gets a new, empty company of their own, so they never see a company they don't belong to."""
    with shared.connect() as c:
        row = _membership(c, account["id"])
        if row is None:
            # a guest always has the demo company to try (one made before companies existed has none yet)
            demo = account.get("kind") == "guest"
            start_company(c, account["id"], name=BUYER["name"] if demo else "", uses_own_data=not demo)
            row = _membership(c, account["id"])
    name = account.get("display_name") or account.get("email") or "Guest"
    return Actor(account["id"], row["company_id"], row["role"], name, account.get("kind") or "password")


def join_invited(c, account_id: str, email: str | None, now: datetime | None = None) -> bool:
    """When an email signs up or signs in: join the company that invited it (the newest invite still valid), with
    the invited role, and use the invite up. Someone who already works with teammates stays where they are (the
    invite waits); a company of one is simply left. True if they joined."""
    email = (email or "").strip().lower()
    if not email:
        return False
    now = now or _now()
    invites = c.execute("SELECT id, company_id, role, expires_at FROM invites WHERE email = ? "
                        "ORDER BY created_at DESC", (email,)).fetchall()
    invite = next((i for i in invites if datetime.fromisoformat(i["expires_at"]) > now), None)
    if invite is None:
        return False
    current = _membership(c, account_id)
    if current and current["company_id"] == invite["company_id"]:
        c.execute("DELETE FROM invites WHERE id = ?", (invite["id"],))
        return False
    if current and c.execute("SELECT COUNT(*) AS n FROM members WHERE company_id = ? AND account_id <> ?",
                             (current["company_id"], account_id)).fetchone()["n"]:
        return False
    c.execute("INSERT INTO members (account_id, company_id, role, added_at) VALUES (?, ?, ?, ?) "
              "ON CONFLICT (account_id) DO UPDATE SET company_id = excluded.company_id, role = excluded.role, "
              "added_at = excluded.added_at", (account_id, invite["company_id"], invite["role"], now.isoformat()))
    c.execute("DELETE FROM invites WHERE id = ?", (invite["id"],))
    return True


def members(company_id: str) -> list[dict]:
    """The company's people: account_id, name, email, role. Admins first, then by name."""
    with shared.connect() as c:
        rows = c.execute("SELECT m.account_id, a.display_name, a.email, m.role FROM members m "
                         "JOIN accounts a ON a.id = m.account_id WHERE m.company_id = ?", (company_id,)).fetchall()
    people = [{"account_id": r["account_id"], "name": r["display_name"] or r["email"] or "Guest",
               "email": r["email"] or "", "role": r["role"]} for r in rows]
    return sorted(people, key=lambda p: (p["role"] != "admin", p["name"].lower()))


# ---------------- what Admins do ----------------
def _require_admin(c, actor: Actor) -> None:
    """Raise NotAllowed unless the actor is, right now, an Admin of the company they act in."""
    row = _membership(c, actor.account_id)
    if not row or row["role"] != "admin" or row["company_id"] != actor.company_id:
        raise NotAllowed(ONLY_ADMINS)


def _admins(c, company_id: str) -> int:
    return c.execute("SELECT COUNT(*) AS n FROM members WHERE company_id = ? AND role = 'admin'",
                     (company_id,)).fetchone()["n"]


def _member_of(c, actor: Actor, account_id: str) -> dict:
    row = _membership(c, account_id)
    if not row or row["company_id"] != actor.company_id:
        raise NotAllowed("That person isn't a member of this company.")
    return row


def invite(actor: Actor, email: str, role: str, now: datetime | None = None) -> dict:
    """Invite an email to the actor's company with a role, for INVITE_DAYS. Inviting the same email again
    renews it with the new role. Returns {id, email, role, expires_at}."""
    # a guest's company disappears after a week of no use: nobody should join it
    if actor.kind == "guest":
        raise NotAllowed("Create an account to invite teammates.")
    email = (email or "").strip().lower()
    # a typo would leave the invite waiting for an address nobody signs in with
    if not EMAIL.fullmatch(email):
        raise ValueError(f"{email or 'That'} is not an email address. Check for typos.")
    if role not in ROLES:
        raise ValueError("Choose a role: Admin or Clerk.")
    now = now or _now()
    with shared.connect() as c:
        _require_admin(c, actor)
        if c.execute("SELECT 1 FROM members m JOIN accounts a ON a.id = m.account_id "
                     "WHERE m.company_id = ? AND lower(a.email) = ?", (actor.company_id, email)).fetchone():
            raise ValueError(f"{email} is already a member of this company.")
        expires = (now + timedelta(days=INVITE_DAYS)).isoformat()
        return c.execute("INSERT INTO invites (company_id, email, role, invited_by, created_at, expires_at) "
                         "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (company_id, email) DO UPDATE SET "
                         "role = excluded.role, invited_by = excluded.invited_by, created_at = excluded.created_at, "
                         "expires_at = excluded.expires_at RETURNING id, email, role, expires_at",
                         (actor.company_id, email, role, actor.name, now.isoformat(), expires)).fetchone()


def pending_invites(company_id: str, now: datetime | None = None) -> list[dict]:
    """Invites not yet used and not expired: id, email, role, invited_by, expires_at. Newest first."""
    now = now or _now()
    with shared.connect() as c:
        rows = c.execute("SELECT id, email, role, invited_by, created_at, expires_at FROM invites "
                         "WHERE company_id = ? ORDER BY created_at DESC", (company_id,)).fetchall()
    return [r for r in rows if datetime.fromisoformat(r["expires_at"]) > now]


def cancel_invite(actor: Actor, invite_id: str) -> None:
    """Withdraw an invite (say it went to the wrong address)."""
    with shared.connect() as c:
        _require_admin(c, actor)
        gone = c.execute("DELETE FROM invites WHERE id = ? AND company_id = ?", (invite_id, actor.company_id))
        if gone.rowcount == 0:
            raise NotAllowed("That invite isn't one of this company's.")


def set_role(actor: Actor, account_id: str, role: str) -> None:
    """Make a member an Admin or a Clerk. The company always keeps at least one Admin."""
    if role not in ROLES:
        raise ValueError("Choose a role: Admin or Clerk.")
    with shared.connect() as c:
        _require_admin(c, actor)
        current = _member_of(c, actor, account_id)
        # without an Admin, nobody could change Settings or clear the queue again
        if current["role"] == "admin" and role != "admin" and _admins(c, actor.company_id) <= 1:
            raise ValueError("A company needs at least one Admin. Make someone else an Admin first.")
        c.execute("UPDATE members SET role = ? WHERE account_id = ?", (role, account_id))


def remove_member(actor: Actor, account_id: str) -> None:
    """Take someone out of the company. Next time they use the app they start a company of their own."""
    with shared.connect() as c:
        _require_admin(c, actor)
        current = _member_of(c, actor, account_id)
        if current["role"] == "admin" and _admins(c, actor.company_id) <= 1:
            raise ValueError("A company needs at least one Admin. Make someone else an Admin first.")
        c.execute("DELETE FROM members WHERE account_id = ?", (account_id,))
