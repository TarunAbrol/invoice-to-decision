"""Companies, members and invites (SPEC 17): Admins run the company, Clerks process invoices.
Runs on the local shared database (the same SQL runs on Supabase, where these tables are server-only)."""
from datetime import datetime, timedelta, timezone

import pytest

from engine import shared, teams

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
ASHA, BEN = "asha@company.example", "ben@company.example"


def account(email, kind="password"):
    """A sign-in account with no company yet."""
    with shared.connect() as c:
        return c.execute("INSERT INTO accounts (kind, email, display_name) VALUES (?, ?, ?) "
                         "RETURNING id, kind, email, display_name",
                         (kind, email, email or "Guest")).fetchone()


def admin(email=ASHA, company="Acme Traders Inc."):
    """Someone who started a company."""
    acc = account(email)
    with shared.connect() as c:
        teams.start_company(c, acc["id"], name=company)
    return teams.actor_for(acc)


def sign_in(acc, now=NOW):
    """What signing in does: join the company that invited this email, if any; then the person as they are now."""
    with shared.connect() as c:
        teams.join_invited(c, acc["id"], acc["email"], now)
    return teams.actor_for(acc)


def clerk_of(boss, email=BEN):
    teams.invite(boss, email, "clerk", now=NOW)
    return sign_in(account(email))


def again(actor):
    """The same person, read afresh (after someone else changed their role)."""
    with shared.connect() as c:
        acc = c.execute("SELECT id, kind, email, display_name FROM accounts WHERE id = ?",
                        (actor.account_id,)).fetchone()
    return teams.actor_for(acc)


def test_a_new_account_is_admin_of_its_own_empty_company():
    acc = account(ASHA)
    me = teams.actor_for(acc)
    assert me.role == "admin" and me.is_admin and me.name == ASHA
    assert [m["account_id"] for m in teams.members(me.company_id)] == [acc["id"]]
    assert teams.actor_for(acc).company_id == me.company_id          # the same company every time


def test_an_admin_invites_by_email_with_a_role():
    asha = admin()
    invite = teams.invite(asha, " Ben@Company.example ", "clerk", now=NOW)
    assert (invite["email"], invite["role"]) == (BEN, "clerk")
    assert invite["expires_at"].startswith("2026-12-22")             # 7 days
    assert [i["email"] for i in teams.pending_invites(asha.company_id, now=NOW)] == [BEN]


def test_an_invited_email_joins_the_company_with_its_role_on_sign_in():
    asha = admin()
    ben = clerk_of(asha)
    assert (ben.company_id, ben.role, ben.is_admin) == (asha.company_id, "clerk", False)
    assert teams.pending_invites(asha.company_id, now=NOW) == []      # used up
    assert [(m["email"], m["role"]) for m in teams.members(asha.company_id)] == [(ASHA, "admin"), (BEN, "clerk")]


def test_an_invite_expires_after_7_days():
    asha = admin()
    teams.invite(asha, BEN, "clerk", now=NOW)
    late = NOW + timedelta(days=7, minutes=1)
    assert teams.pending_invites(asha.company_id, now=late) == []
    ben = sign_in(account(BEN), now=late)
    assert ben.company_id != asha.company_id and ben.role == "admin"  # a company of their own instead


def test_a_cancelled_invite_does_not_join():
    asha = admin()
    invite = teams.invite(asha, BEN, "clerk", now=NOW)
    teams.cancel_invite(asha, invite["id"])
    assert sign_in(account(BEN)).company_id != asha.company_id


def test_a_clerk_cannot_invite_change_roles_or_remove():
    asha = admin()
    ben = clerk_of(asha)
    invite = teams.invite(asha, "cy@company.example", "clerk", now=NOW)
    with pytest.raises(teams.NotAllowed):
        teams.invite(ben, "dee@company.example", "clerk", now=NOW)
    with pytest.raises(teams.NotAllowed):
        teams.set_role(ben, ben.account_id, "admin")
    with pytest.raises(teams.NotAllowed):
        teams.remove_member(ben, asha.account_id)
    with pytest.raises(teams.NotAllowed):
        teams.cancel_invite(ben, invite["id"])


def test_the_last_admin_cannot_be_removed_or_demoted():
    asha = admin()
    with pytest.raises(ValueError, match="at least one Admin"):
        teams.set_role(asha, asha.account_id, "clerk")
    with pytest.raises(ValueError, match="at least one Admin"):
        teams.remove_member(asha, asha.account_id)
    teams.invite(asha, BEN, "admin", now=NOW)
    ben = sign_in(account(BEN))
    teams.set_role(ben, asha.account_id, "clerk")                    # with two Admins, one may step down
    assert again(asha).role == "clerk"


def test_a_demoted_admin_loses_their_rights_at_once():
    asha = admin()
    teams.invite(asha, BEN, "admin", now=NOW)
    ben = sign_in(account(BEN))
    teams.set_role(ben, asha.account_id, "clerk")
    with pytest.raises(teams.NotAllowed):                             # asha's old screen still says Admin
        teams.invite(asha, "cy@company.example", "clerk", now=NOW)


def test_a_removed_member_gets_a_new_empty_company():
    asha = admin()
    ben = clerk_of(asha)
    teams.remove_member(asha, ben.account_id)
    ben_now = again(ben)
    assert ben_now.company_id != asha.company_id and ben_now.role == "admin"
    assert [m["account_id"] for m in teams.members(asha.company_id)] == [asha.account_id]


def test_someone_in_a_team_is_not_moved_by_an_invite():
    asha, cy = admin(), admin("cy@other.example", "Other Co")
    dee_account = account("dee@company.example")
    teams.invite(cy, "dee@company.example", "clerk", now=NOW)
    assert sign_in(dee_account).company_id == cy.company_id
    teams.invite(asha, "dee@company.example", "admin", now=NOW)
    assert sign_in(dee_account).company_id == cy.company_id          # has teammates: stays put
    assert len(teams.pending_invites(asha.company_id, now=NOW)) == 1  # the invite waits


def test_a_guest_cannot_invite():
    guest = teams.actor_for(account(None, kind="guest"))
    assert guest.is_admin
    with pytest.raises(teams.NotAllowed, match="Create an account"):
        teams.invite(guest, BEN, "clerk", now=NOW)


def test_an_invite_needs_an_email_address_and_a_role():
    asha = admin()
    with pytest.raises(ValueError, match="email address"):
        teams.invite(asha, "ben at company", "clerk", now=NOW)
    with pytest.raises(ValueError, match="role"):
        teams.invite(asha, BEN, "owner", now=NOW)


def test_inviting_a_current_member_is_refused():
    asha = admin()
    with pytest.raises(ValueError, match="already"):
        teams.invite(asha, ASHA, "clerk", now=NOW)


def test_inviting_again_renews_the_invite():
    asha = admin()
    teams.invite(asha, BEN, "clerk", now=NOW)
    renewed = teams.invite(asha, BEN, "admin", now=NOW + timedelta(days=5))
    assert renewed["role"] == "admin" and renewed["expires_at"].startswith("2026-12-27")
    assert len(teams.pending_invites(asha.company_id, now=NOW)) == 1


def test_an_admin_acts_only_on_their_own_company():
    asha, cy = admin(), admin("cy@other.example", "Other Co")
    with pytest.raises(teams.NotAllowed):
        teams.remove_member(asha, cy.account_id)
    with pytest.raises(teams.NotAllowed):
        teams.set_role(asha, cy.account_id, "clerk")
    invite = teams.invite(cy, "x@other.example", "clerk", now=NOW)
    with pytest.raises(teams.NotAllowed):
        teams.cancel_invite(asha, invite["id"])


def test_a_guest_without_a_company_gets_the_demo_company():
    """A guest made before companies existed (or while the database was being upgraded) still gets the demo."""
    guest = account("", "guest")
    person = teams.actor_for(guest)
    with shared.connect() as c:
        company = c.execute("SELECT name, uses_own_data FROM companies WHERE id = ?", (person.company_id,)).fetchone()
    assert (company["name"], bool(company["uses_own_data"])) == ("Wide World Importers", False)
