"""Send to vendor: a drafted vendor email opened in the person's own mail app, through a mailto link.

The app never sends email itself. The link fills in the address, subject and message; the person reads the
email in their mail app, changes what they like and presses Send there. The vendor's address is known only when
the invoice came by email: it is that email's sender, unless the sender works at our own company (someone who
forwarded the invoice by hand). Otherwise the person types the address in.
"""
from __future__ import annotations

import re
from email.utils import parseaddr
from urllib.parse import quote

# a plain address only: "?", "&" or "," in it would add fields to the link (another recipient, a hidden copy)
ADDRESS = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")
SUBJECT = "Subject: "


def split_draft(text: str) -> tuple[str, str]:
    """(subject, message) of a draft written as "Subject: ...", a blank line, then the message.
    A draft without a subject line is all message."""
    first, _, rest = text.strip().partition("\n\n")
    if first.startswith(SUBJECT) and "\n" not in first:
        return first[len(SUBJECT):].strip(), rest.strip()
    return "", text.strip()


def vendor_address(result: dict, own_email: str = "") -> str:
    """Who to send the email to: the sender of the email the invoice came in, or "" when there was no email,
    the sender isn't a plain address, or the sender is at our own company (the domain of own_email)."""
    sender = (result.get("email") or {}).get("sender") or ""
    address = parseaddr(sender)[1].strip().lower()
    if not ADDRESS.fullmatch(address):
        return ""
    own_domain = own_email.strip().lower().rpartition("@")[2]
    # a colleague who forwarded the invoice by hand shows as its sender: the vendor isn't them
    if own_domain and address.rpartition("@")[2] == own_domain:
        return ""
    return address


def mailto(to: str, subject: str, body: str) -> str:
    """The link that opens a new email in the person's mail app. Spaces become %20 and line breaks %0D%0A, as
    mail apps expect (RFC 6068); everything else that could end a field early (#, &, ?) is encoded too."""
    body = body.replace("\r\n", "\n").replace("\n", "\r\n")
    return f"mailto:{quote(to, safe='@')}?subject={quote(subject, safe='')}&body={quote(body, safe='')}"


def send_link(result: dict, text: str, own_email: str = "") -> str:
    """The mailto link for one drafted vendor email about this invoice."""
    return mailto(vendor_address(result, own_email), *split_draft(text))
