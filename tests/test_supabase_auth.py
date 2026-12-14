"""Email + password through Supabase Auth's HTTP API, with the network replaced by canned answers."""
import pytest
import requests

from engine import supabase_auth
from engine.supabase_auth import AuthFailed, SupabaseAuth

URL, KEY = "https://example.supabase.co", "sb_publishable_test"


class Reply:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.ok = status < 400

    def json(self):
        return self._body


@pytest.fixture
def server(monkeypatch):
    """Answers the next request with server['reply'] and records what was sent."""
    seen = {"reply": Reply(200, {})}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, body=json, headers=headers, timeout=timeout)
        if isinstance(seen["reply"], Exception):
            raise seen["reply"]
        return seen["reply"]
    monkeypatch.setattr(supabase_auth.requests, "post", post)
    return seen


SESSION = {"access_token": "jwt", "refresh_token": "r", "user": {"id": "user-1", "email": "asha@example.com"}}


def test_sign_in_returns_the_user_and_sends_the_key_as_apikey(server):
    server["reply"] = Reply(200, SESSION)
    assert SupabaseAuth(URL, KEY).sign_in(" Asha@Example.com ", "pw-12345") == {"user_id": "user-1",
                                                                               "email": "asha@example.com"}
    assert server["url"] == f"{URL}/auth/v1/token?grant_type=password"
    assert server["body"] == {"email": "asha@example.com", "password": "pw-12345"}
    assert server["headers"] == {"apikey": KEY} and server["timeout"]


def test_a_wrong_password_is_said_plainly(server):
    server["reply"] = Reply(400, {"code": 400, "error_code": "invalid_credentials", "msg": "Invalid login credentials"})
    with pytest.raises(AuthFailed, match="^Wrong email or password.$"):
        SupabaseAuth(URL, KEY).sign_in("asha@example.com", "nope")


def test_signing_up_with_a_taken_email_says_sign_in_instead(server):
    server["reply"] = Reply(422, {"code": 422, "error_code": "user_already_exists", "msg": "User already registered"})
    with pytest.raises(AuthFailed, match="already exists"):
        SupabaseAuth(URL, KEY).sign_up("asha@example.com", "pw-12345678")


def test_a_sign_up_without_a_session_is_not_let_in(server):
    """With email confirmation on, Supabase answers with a bare user (even for someone else's unconfirmed
    address), so only an answer that carries a session signs anyone in."""
    server["reply"] = Reply(200, {"id": "user-2", "email": "ravi@example.com"})
    with pytest.raises(AuthFailed, match="confirm"):
        SupabaseAuth(URL, KEY).sign_up("ravi@example.com", "pw-12345678")
    server["reply"] = Reply(200, SESSION)
    assert SupabaseAuth(URL, KEY).sign_up("asha@example.com", "pw-12345678")["user_id"] == "user-1"


def test_too_many_attempts_and_outages_get_their_own_messages(server):
    server["reply"] = Reply(429, {"code": 429, "msg": "Request rate limit reached"})
    with pytest.raises(AuthFailed, match="Too many attempts"):
        SupabaseAuth(URL, KEY).sign_in("asha@example.com", "pw")
    server["reply"] = requests.ConnectionError("no route")
    with pytest.raises(AuthFailed, match="isn't available"):
        SupabaseAuth(URL, KEY).sign_in("asha@example.com", "pw")
    server["reply"] = Reply(500, "not json")
    with pytest.raises(AuthFailed, match="isn't available"):
        SupabaseAuth(URL, KEY).sign_in("asha@example.com", "pw")


def test_obviously_bad_input_never_reaches_the_server(server):
    server["reply"] = AssertionError("should not be called")
    with pytest.raises(AuthFailed, match="valid email"):
        SupabaseAuth(URL, KEY).sign_in("not-an-email", "pw")
    with pytest.raises(AuthFailed, match="at least 8"):
        SupabaseAuth(URL, KEY).sign_up("asha@example.com", "short")
