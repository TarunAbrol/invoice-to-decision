"""Email + password accounts through Supabase Auth's HTTP API.

Two calls: sign up (POST /auth/v1/signup) and sign in (POST /auth/v1/token?grant_type=password), each with the
project's publishable key in the apikey header. Nothing is kept between calls, so one server can serve many
people without mixing their sign-ins. Errors are identified by Supabase's error_code (its docs warn that the
message text and HTTP status may change) and turned into one plain sentence for the person.
Passwords are sent to Supabase and nowhere else: never stored, printed or logged here.
"""
from __future__ import annotations

import re

import requests

MIN_PASSWORD = 8
TIMEOUT_SECONDS = 10
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

TAKEN = "An account with this email already exists. Sign in instead."
MESSAGES = {
    "invalid_credentials": "Wrong email or password.",
    "invalid_grant": "Wrong email or password.",          # older Supabase Auth versions
    "user_already_exists": TAKEN,
    "email_exists": TAKEN,
    "weak_password": f"Choose a stronger password: at least {MIN_PASSWORD} characters, mixing letters and numbers.",
    "email_not_confirmed": "Confirm your email first: check your inbox for the link.",
    "email_address_invalid": "Enter a valid email address.",
    "signup_disabled": "New accounts are closed right now. Try the demo instead.",
}
RATE_LIMITED = "Too many attempts. Wait a minute and try again."
UNAVAILABLE = "Sign-in isn't available right now. Try again in a moment, or try the demo."
REJECTED = "That didn't work. Check your email and password."
CONFIRM_FIRST = "Check your inbox to confirm your email, then sign in."


class AuthFailed(Exception):
    """A sign-in or sign-up that didn't work. str(error) is the sentence to show the person."""


class SupabaseAuth:
    def __init__(self, url: str, publishable_key: str):
        self.url, self.key = url.rstrip("/"), publishable_key

    def sign_in(self, email: str, password: str) -> dict:
        """{user_id, email} of the Supabase user, or AuthFailed."""
        email = _clean_email(email)
        return _user(self._post("/auth/v1/token?grant_type=password", {"email": email, "password": password}))

    def sign_up(self, email: str, password: str) -> dict:
        """Create a Supabase user and return {user_id, email}, or AuthFailed."""
        email = _clean_email(email)
        if len(password or "") < MIN_PASSWORD:
            raise AuthFailed(f"Use at least {MIN_PASSWORD} characters for your password.")
        data = self._post("/auth/v1/signup", {"email": email, "password": password})
        # Only an answer carrying a session proves a new, usable account. With email confirmation on, Supabase
        # answers with a bare user, even for an existing unconfirmed address, which must not sign anyone in.
        if not data.get("access_token"):
            raise AuthFailed(CONFIRM_FIRST)
        return _user(data)

    def _post(self, path: str, body: dict) -> dict:
        try:
            reply = requests.post(self.url + path, json=body, headers={"apikey": self.key}, timeout=TIMEOUT_SECONDS)
        except requests.RequestException:
            raise AuthFailed(UNAVAILABLE) from None
        if reply.status_code == 429:   # Supabase's rate limits always answer 429
            raise AuthFailed(RATE_LIMITED)
        try:
            data = reply.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise AuthFailed(UNAVAILABLE)
        if reply.ok:
            return data
        if data.get("error_code") in MESSAGES or data.get("error") in MESSAGES:
            raise AuthFailed(MESSAGES.get(data.get("error_code")) or MESSAGES[data["error"]])
        raise AuthFailed(UNAVAILABLE if reply.status_code >= 500 else REJECTED)


def _clean_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL.fullmatch(email):
        raise AuthFailed("Enter a valid email address.")
    return email


def _user(session: dict) -> dict:
    user = session.get("user") or {}
    if not user.get("id"):
        raise AuthFailed(UNAVAILABLE)
    return {"user_id": user["id"], "email": (user.get("email") or "").lower()}
