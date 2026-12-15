"""Checking the app's Gmail mailbox over IMAP: read-only, only the account's own address, nothing fetched twice."""
import imaplib

import pytest

from engine import mailbox

CODE = "3f9a1c0b7e2d"
ADDRESS = f"ap-inbox+{CODE}@example.com"
PASSWORD = "abcdefghijklmnop"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("INBOX_ADDRESS", "ap-inbox@example.com")
    monkeypatch.setenv("INBOX_APP_PASSWORD", "abcd efgh ijkl mnop")      # as Google shows it, with spaces


class FakeGmail:
    """The few IMAP commands the app uses, answering like Gmail does. messages: {uid: (gmail id, raw bytes)}."""

    def __init__(self, messages: dict[int, tuple[str, bytes]], fail_login: bool = False):
        self.messages, self.fail_login, self.calls = messages, fail_login, []

    def login(self, user, password):
        self.calls.append(("login", user, password))
        if self.fail_login:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
                      b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"']

    def select(self, mailbox_name, readonly=False):
        self.calls.append(("select", mailbox_name, readonly))
        return "OK", [str(len(self.messages)).encode()]

    def uid(self, command, *args):
        self.calls.append(("uid", command, *args))
        if command == "SEARCH":
            return "OK", [b" ".join(str(u).encode() for u in sorted(self.messages))]
        uids, what = args
        wanted = [int(u) for u in (uids.decode() if isinstance(uids, bytes) else uids).split(",")]
        if what == "(X-GM-MSGID)":
            return "OK", [f"{i} (X-GM-MSGID {self.messages[u][0]} UID {u})".encode() for i, u in enumerate(wanted, 1)]
        assert what == "(BODY.PEEK[])"                 # PEEK: reading never marks an email as read
        out = []
        for i, u in enumerate(wanted, 1):
            raw = self.messages[u][1]
            out += [(f"{i} (UID {u} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        return "OK", out

    def logout(self):
        self.calls.append(("logout",))


def test_each_account_gets_a_plus_address_on_the_apps_mailbox(configured):
    assert mailbox.configured()
    assert mailbox.address(CODE) == ADDRESS
    assert mailbox.address("../INBOX") is None                     # only a real code makes an address


def test_without_both_secrets_email_is_off(monkeypatch):
    monkeypatch.setenv("INBOX_ADDRESS", "ap-inbox@example.com")
    assert not mailbox.configured() and mailbox.address(CODE) is None
    with pytest.raises(mailbox.MailboxError):
        mailbox.fetch(CODE, set(), connect=lambda: FakeGmail({}))


def test_checking_is_read_only_and_searches_only_this_accounts_address(configured):
    gmail = FakeGmail({7: ("1001", b"Subject: one\r\n\r\nhi")})
    assert mailbox.fetch(CODE, set(), connect=lambda: gmail) == [("1001", b"Subject: one\r\n\r\nhi")]
    assert ("login", "ap-inbox@example.com", PASSWORD) in gmail.calls    # spaces taken out of the app password
    assert ("select", '"[Gmail]/All Mail"', True) in gmail.calls       # All Mail, read-only
    search = next(c for c in gmail.calls if c[:2] == ("uid", "SEARCH"))
    assert search[2] == "X-GM-RAW" and f"deliveredto:{ADDRESS}" in search[3] and "newer_than:30d" in search[3]
    assert not any(c[1] in ("STORE", "COPY", "MOVE", "EXPUNGE") for c in gmail.calls if c[0] == "uid")
    assert gmail.calls[-1] == ("logout",)


def test_emails_already_kept_are_not_downloaded_again(configured):
    gmail = FakeGmail({1: ("1001", b"one"), 2: ("1002", b"two")})
    assert mailbox.fetch(CODE, {"1001"}, connect=lambda: gmail) == [("1002", b"two")]
    downloads = [c for c in gmail.calls if c[:2] == ("uid", "FETCH") and c[3] == "(BODY.PEEK[])"]
    assert [c[2] for c in downloads] == [b"2"]


def test_the_newest_20_come_first(configured):
    gmail = FakeGmail({u: (str(5000 + u), f"mail {u}".encode()) for u in range(1, 31)})
    got = mailbox.fetch(CODE, set(), connect=lambda: gmail)
    assert [m for m, _ in got] == [str(5000 + u) for u in range(30, 10, -1)]


def test_a_failure_is_a_mailbox_error_that_never_carries_the_password(configured):
    gmail = FakeGmail({}, fail_login=True)
    with pytest.raises(mailbox.MailboxError) as e:
        mailbox.fetch(CODE, set(), connect=lambda: gmail)
    assert PASSWORD not in str(e.value) and "abcd" not in str(e.value)
    assert gmail.calls[-1] == ("logout",)


def test_a_readable_code_makes_a_readable_address_and_nothing_else_does(configured):
    assert mailbox.address("asha") == "ap-inbox+asha@example.com"
    assert mailbox.address("ravi.k-2") == "ap-inbox+ravi.k-2@example.com"
    for bad in ['x" OR y', "a b", "", "-x", "x" * 41, "Upper"]:
        assert mailbox.address(bad) is None
