"""The app's Gmail mailbox, read over IMAP.

Every account has its own address on one mailbox through Gmail's plus addressing: mail sent to
ap-inbox+asha@example.com arrives in ap-inbox@example.com, and the code after the + says whose it is. An
email account's code comes from its sign-in address (asha); a guest's is random. A company sets its AP
mailbox to forward invoices to this address, so vendors keep sending to the address they know.
The mailbox is set by two secrets, INBOX_ADDRESS and INBOX_APP_PASSWORD (a Gmail app password). Without both,
email intake is off.

Reading is read-only: the mailbox is opened read-only and messages are fetched with BODY.PEEK, so nothing is
marked, moved or deleted. The app password is read through get_setting and never shown or logged.
"""
from __future__ import annotations

import imaplib
import re

from .settings import get_setting

IMAP_HOST, IMAP_PORT = "imap.gmail.com", 993
TIMEOUT_SECONDS = 15
MAX_PER_CHECK = 20          # newest emails looked at per check
DAYS = 30                   # how far back a check looks
CODE = re.compile(r"[a-z0-9](?:[a-z0-9._-]{0,38}[a-z0-9])?")   # nothing that could change a Gmail search
LIST_LINE = re.compile(r'\((?P<flags>[^)]*)\) "[^"]*" (?P<name>.+)')


class MailboxError(Exception):
    """The mailbox couldn't be reached or read. The message names the kind of failure, never a secret."""


def _credentials() -> tuple[str, str] | None:
    address = (get_setting("INBOX_ADDRESS") or "").strip()
    password = re.sub(r"\s", "", get_setting("INBOX_APP_PASSWORD") or "")   # Google shows it in groups of four
    return (address, password) if "@" in address and password else None


def configured() -> bool:
    """True when this server has a mailbox to read."""
    return _credentials() is not None


def address(code: str) -> str | None:
    """An account's own address: the mailbox's address with +code, or None when email is off."""
    credentials = _credentials()
    if not credentials or not CODE.fullmatch(code or ""):
        return None
    local, domain = credentials[0].split("@", 1)
    return f"{local.split('+')[0]}+{code}@{domain}"


def _connect():
    return imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=TIMEOUT_SECONDS)


def _all_mail(imap) -> str:
    """The folder with every email (Gmail's All Mail, whatever its language), so archiving doesn't hide one.
    Spam and Trash are not in it."""
    _, lines = imap.list()
    for line in lines or []:
        found = LIST_LINE.match(line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line))
        if found and "\\All" in found["flags"].split():
            return found["name"].strip()
    return "INBOX"


def _gmail_ids(imap, uids: list[bytes]) -> list[tuple[bytes, str]]:
    """(uid, Gmail's id for the email) for each uid, in the order given."""
    _, lines = imap.uid("FETCH", b",".join(uids), "(X-GM-MSGID)")
    ids = {}
    for line in lines or []:
        text = line.decode() if isinstance(line, bytes) else str(line)
        uid, gmail_id = re.search(r"UID (\d+)", text), re.search(r"X-GM-MSGID (\d+)", text)
        if uid and gmail_id:
            ids[uid.group(1).encode()] = gmail_id.group(1)
    return [(uid, ids[uid]) for uid in uids if uid in ids]


def _download(imap, uid: bytes) -> bytes:
    _, parts = imap.uid("FETCH", uid, "(BODY.PEEK[])")       # PEEK: reading never marks it as read
    return next(part[1] for part in parts if isinstance(part, tuple))


def fetch(code: str, known: set[str], connect=None) -> list[tuple[str, bytes]]:
    """New emails sent to this account's address in the last 30 days, newest first, at most 20: (Gmail's id, raw
    email). Emails whose id is in known are skipped without downloading them. connect: makes the IMAP connection
    (tests pass a fake). Raises MailboxError."""
    credentials, to = _credentials(), address(code)
    if not credentials or not to:
        raise MailboxError("email intake is not set up")
    try:
        imap = (connect or _connect)()
    except Exception as e:                   # no network, DNS, TLS or a timeout
        raise MailboxError(type(e).__name__) from None
    try:
        imap.login(*credentials)
        imap.select(_all_mail(imap), readonly=True)
        # Gmail's own search, through its IMAP extension: emails delivered to this account's address
        _, found = imap.uid("SEARCH", "X-GM-RAW", f'"deliveredto:{to} newer_than:{DAYS}d"')
        uids = (found[0] or b"").split()[-MAX_PER_CHECK:] if found else []
        if not uids:
            return []
        new = [(uid, gmail_id) for uid, gmail_id in _gmail_ids(imap, uids) if gmail_id not in known]
        return [(gmail_id, _download(imap, uid)) for uid, gmail_id in reversed(new)]
    except Exception as e:                   # wrong password, Gmail down, an unexpected reply
        raise MailboxError(type(e).__name__) from None   # from None: the original text never travels on
    finally:
        try:
            imap.logout()
        except Exception:
            pass
