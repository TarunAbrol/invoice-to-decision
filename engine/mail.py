"""Reading one email: who sent it, what it says, which PDF invoices it carries and which POs it names.

No network here: this takes the raw bytes of an email (engine/mailbox.py fetches them) and returns plain values.
An email that was forwarded keeps the person who forwarded it as its sender; the PDFs and PO numbers of the
original are still found, whether it was forwarded inline or attached as an email file (.eml).
"""
from __future__ import annotations

import email
import html
import re
from dataclasses import dataclass, field
from datetime import timezone
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime

from .parse import norm_po

MAX_PDFS = 5                       # per email: more are left out
MAX_PDF_BYTES = 5 * 1024 * 1024    # per PDF: invoices are far smaller; bigger files are noted, not kept
BODY_CHARS = 2000                  # of the email's text, enough to show and to find a PO in

# "PO", "P.O." or "po", then a year and a number: PO-2026-0022, PO/2026/22, po 2026-0031, P.O. 2026/0040
PO_REFERENCE = re.compile(r"\bP\.?O\b\.?\W{0,3}(20\d{2})\D{0,3}(\d{1,5})\b", re.IGNORECASE)


@dataclass
class Attachment:
    file_name: str
    data: bytes | None          # None when it isn't kept (see note)
    note: str | None = None     # why it can't be processed, for the person to see


@dataclass
class ParsedEmail:
    sender: str
    subject: str
    received_at: str            # ISO time in UTC, or "" when the email has no readable date
    body: str
    recipients: list[str] = field(default_factory=list)     # addresses in Delivered-To, To and Cc, lower case
    attachments: list[Attachment] = field(default_factory=list)
    po_refs: list[str] = field(default_factory=list)        # PO numbers named in the email, normalised


def po_references(text: str) -> list[str]:
    """PO numbers named in a piece of text, normalised the way the invoice's PO is, each once, in order."""
    found = []
    for year, number in PO_REFERENCE.findall(text or ""):
        po = norm_po(f"PO-{year}-{number}")
        if po not in found:
            found.append(po)
    return found


def _text_of(message: EmailMessage) -> str:
    """The readable text of one email: its plain-text part, else its HTML part with the markup removed."""
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)     # code is not text
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = html.unescape(text)
    return text.strip()


def _is_pdf(part) -> bool:
    """A PDF is labelled application/pdf, or carries a .pdf name (some mail programs label every file generically)."""
    name = (part.get_filename() or "").lower()
    return part.get_content_type() == "application/pdf" or name.endswith(".pdf")


def _attachments(message: EmailMessage) -> list[Attachment]:
    out = []
    for part in message.walk():                 # walks into attached emails too
        if part.is_multipart() or not _is_pdf(part):
            continue
        if len(out) == MAX_PDFS:
            break
        data = part.get_payload(decode=True) or b""
        name = _line(part.get_filename() or "") or "attachment.pdf"
        # a PDF this big is not an invoice we should hold in the database
        if len(data) > MAX_PDF_BYTES:
            out.append(Attachment(name, None, f"Larger than {MAX_PDF_BYTES // (1024 * 1024)} MB"))
        else:
            out.append(Attachment(name, data))
    return out


def _attached_emails(message: EmailMessage) -> list[EmailMessage]:
    """Emails attached to this one (a forward sent as an attachment)."""
    return [part.get_payload()[0] for part in message.walk() if part.get_content_type() == "message/rfc822"]


def _line(text: str) -> str:
    """Header text as one line: line breaks would let a subject or name break out of the app's HTML, and the
    database refuses NUL characters."""
    return " ".join(text.replace("\x00", "").split())


def _headers(message: EmailMessage, name: str) -> list[str]:
    """Every value of one header as text. A malformed one (a line break inside a name) is read from its raw form."""
    try:
        return [str(v) for v in message.get_all(name, [])]
    except ValueError:
        return [str(make_header(decode_header(v))) for k, v in message.raw_items() if k.lower() == name.lower()]


def _received_at(message: EmailMessage) -> str:
    try:
        return parsedate_to_datetime(str(message["Date"])).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return ""


def parse_email(raw: bytes) -> ParsedEmail:
    """Read an email from its raw bytes (RFC 5322, as IMAP returns it)."""
    message = email.message_from_bytes(raw, policy=policy.default)
    body = _text_of(message)
    # A forward sent as an attachment has its subject and text inside the attached email: search those too.
    subject = _line(" ".join(_headers(message, "Subject")))
    searched = [subject, body]
    for inner in _attached_emails(message):
        searched += [" ".join(_headers(inner, "Subject")), _text_of(inner)]
    headers = [v for name in ("Delivered-To", "To", "Cc") for v in _headers(message, name)]
    return ParsedEmail(
        sender=_line(" ".join(_headers(message, "From"))),
        subject=subject,
        received_at=_received_at(message),
        body=body.replace("\x00", "")[:BODY_CHARS],
        recipients=[address.lower() for _, address in getaddresses(headers) if address],
        attachments=_attachments(message),
        po_refs=po_references("\n".join(searched)),
    )
