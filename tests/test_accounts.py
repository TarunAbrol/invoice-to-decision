"""Accounts and sessions: guests and email accounts, and a session cookie that is never stored as written.
Runs on the local shared database (the same SQL runs on Supabase, where these tables are server-only)."""
import hashlib
from datetime import datetime, timedelta, timezone

from engine import accounts, shared


def rows(table):
    with shared.connect() as c:
        return c.execute(f"SELECT * FROM {table}").fetchall()


def test_trying_the_demo_makes_a_guest_with_a_session():
    account, token = accounts.create_guest()
    assert account["kind"] == "guest" and account["display_name"] == "Guest"
    assert accounts.account_for_token(token)["id"] == account["id"]


def test_the_session_token_is_stored_hashed_never_as_written():
    _, token = accounts.create_guest()
    [session] = rows("sessions")
    assert session["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in str(rows("sessions")) and token not in str(rows("accounts"))
    assert len(token) >= 40                                            # 32 random bytes


def test_a_revoked_session_no_longer_signs_in():
    _, token = accounts.create_guest()
    accounts.revoke(token)
    assert accounts.account_for_token(token) is None


def test_an_expired_session_no_longer_signs_in():
    _, token = accounts.create_guest()
    later = datetime.now(timezone.utc) + timedelta(days=accounts.SESSION_DAYS, minutes=1)
    assert accounts.account_for_token(token, now=later) is None
    assert rows("sessions") == []                                      # and is cleaned up


def test_unknown_or_malformed_tokens_sign_nobody_in():
    accounts.create_guest()
    for token in (None, "", "not-a-token", "x" * 5000):
        assert accounts.account_for_token(token) is None


def test_signing_in_again_finds_the_same_account():
    first = accounts.password_account("auth-user-1", "asha@example.com")
    again = accounts.password_account("auth-user-1", "asha@example.com")
    assert first["id"] == again["id"] and first["kind"] == "password" and first["email"] == "asha@example.com"
    assert accounts.password_account("auth-user-9", "other@example.com")["id"] != first["id"]


def test_a_guest_who_signs_up_keeps_their_work():
    guest, _ = accounts.create_guest()
    account = accounts.password_account("auth-user-2", "ravi@example.com", guest_id=guest["id"])
    assert account["id"] == guest["id"] and account["kind"] == "password"


def test_a_session_signs_in_its_own_account_only():
    a, token_a = accounts.create_guest()
    b, token_b = accounts.create_guest()
    assert accounts.account_for_token(token_a)["id"] == a["id"]
    assert accounts.account_for_token(token_b)["id"] == b["id"] != a["id"]


def profile(account_id):
    with shared.connect() as c:
        row = c.execute("SELECT company_name, company_gstin, company_state, uses_own_data FROM accounts WHERE id = ?",
                        (account_id,)).fetchone()
    return row["company_name"], row["company_gstin"], row["company_state"], bool(row["uses_own_data"])


def test_a_new_email_account_starts_blank_without_the_demo_company():
    account = accounts.password_account("auth-new", "new@example.com")
    assert profile(account["id"]) == ("", "", "", True)


def test_a_guest_who_signs_up_keeps_the_demo_company():
    guest, _ = accounts.create_guest()
    accounts.password_account("auth-guest", "guest@example.com", guest_id=guest["id"])
    assert profile(guest["id"]) == ("Wide World Importers India Pvt Ltd", "29AAACW4127K1Z3", "29", False)


def test_signing_in_again_keeps_the_company_the_account_set_up():
    account = accounts.password_account("auth-acme", "acme@example.com")
    with shared.connect() as c:
        c.execute("UPDATE accounts SET company_name = 'Acme Traders Pvt Ltd' WHERE id = ?", (account["id"],))
    accounts.password_account("auth-acme", "acme@example.com")
    assert profile(account["id"])[0] == "Acme Traders Pvt Ltd"


def inbox_code(account_id):
    with shared.connect() as c:
        return c.execute("SELECT inbox_code FROM accounts WHERE id = ?", (account_id,)).fetchone()["inbox_code"]


def test_an_email_account_gets_a_readable_address_on_the_apps_mailbox():
    account = accounts.password_account("auth-d1", "Asha@Company.Example")
    assert inbox_code(account["id"]) == "asha"
    accounts.password_account("auth-d1", "Asha@Company.Example")              # signing in again keeps it
    assert inbox_code(account["id"]) == "asha"


def test_two_accounts_with_the_same_name_before_the_at_get_different_addresses():
    accounts.password_account("auth-d1", "asha@company.example")
    other = accounts.password_account("auth-d2", "asha@other.example")
    assert inbox_code(other["id"]) == "asha-2"


def test_a_guest_who_signs_up_gets_a_readable_address():
    guest, _ = accounts.create_guest()
    account = accounts.password_account("auth-g", "Ravi.K+ap@company.example", guest_id=guest["id"])
    assert inbox_code(account["id"]) == "ravi.k"


def test_a_readable_address_has_only_safe_characters():
    assert accounts.inbox_alias('a"b c!@x.com') == "abc"            # nothing that could change a Gmail search
    assert accounts.inbox_alias("-._@x.com") == ""                  # nothing left: the random code stays
