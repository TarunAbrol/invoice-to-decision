"""Reusable interface pieces: header, stage stepper, decision card, AI read details, fields table.

Anything that came from an invoice (vendor names, numbers, messages quoting them) is HTML-escaped before it
goes into custom HTML: a visitor could upload a PDF whose text contains markup.
"""
from __future__ import annotations

import html
from datetime import datetime

import pandas as pd
import streamlit as st

from engine.ai.assist import template_email, vendor_reason
from engine.ai.catalogue import format_usd
from engine.reader import render_pages
from engine import compose, rules

from .theme import DECISION_STYLE, STATE_STYLE, icon

INPUT_MODE_TEXT = {"pdf": "Read the PDF file directly", "images": "Read page images",
                   "text": "Read the text layer / OCR text"}


def esc(value) -> str:
    return html.escape("" if value is None else str(value))


def usd(amount) -> str:
    """US dollars for display: $295,000.00."""
    return "—" if amount is None else rules.usd(amount)


def nice_date(iso: str | None) -> str:
    """'2026-12-13T10:02:11' -> '13 Dec 2026'."""
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return iso


def card_title(text: str, step: int | None = None) -> None:
    number = f'<span class="itd-step-no">{step}</span>' if step else ""
    st.markdown(f'<div class="itd-card-title">{number}{esc(text)}</div>', unsafe_allow_html=True)


def chip(text: str, muted: bool = False, fg: str | None = None, bg: str | None = None, border: str | None = None,
         icon_name: str | None = None) -> str:
    style = ";".join(f"{k}:{v}" for k, v in (("color", fg), ("background", bg), ("border-color", border)) if v)
    mark = icon(icon_name, 13) if icon_name else ""
    cls = "itd-chip itd-chip-muted" if muted else "itd-chip"
    return f'<span class="{cls}" style="{style}">{mark}{esc(text)}</span>'


def decision_chip(decision: str, strong: bool = False) -> str:
    s = DECISION_STYLE[decision]
    html_chip = chip(s["label"], fg=s["fg"], bg=s["bg"], border=s["border"], icon_name=s["icon"])
    return html_chip.replace('class="itd-chip"', 'class="itd-chip itd-chip-strong"') if strong else html_chip


def header(reader_label: str, workspace: str | None = None, ocr_ok: bool = True,
           company: str = "Wide World Importers") -> None:
    chips = [chip(f"Reader: {reader_label}", icon_name="spark")]
    if workspace:
        chips.append(chip(f"Workspace {workspace}", muted=True))
    chips.append(chip("OCR ready" if ocr_ok else "OCR not available on this server", muted=True))
    st.markdown(f"""
<div class="itd-header">
  <div class="itd-brand">
    <div class="itd-logo">{icon("file", 22, "#ffffff", 2)}</div>
    <div><div class="itd-name">Invoice to Decision</div>
         <div class="itd-tagline">Accounts payable{f" · {esc(company)}" if company else ""}</div></div>
  </div>
  <div class="itd-header-chips">{''.join(chips)}</div>
</div>""", unsafe_allow_html=True)


# ---------------- the live stage stepper ----------------
def _check_key(check: dict) -> str:
    if check["action"]:
        return check["action"]
    return {"pass": "ok", "info": "info", "warn": "warn", "fail": "REVIEW"}[check["outcome"]]


def _check_row(check: dict) -> str:
    key = _check_key(check)
    color, name = ("#2457d6", "circle") if key == "info" else STATE_STYLE[key]
    return (f'<li>{icon(name, 15, color)}<span><b>{esc(check["label"])}</b>: {esc(check["message"])}</span></li>')


def stage_time(ms) -> str:
    """A stage's real duration. Checks run in well under a millisecond: say so rather than show "0 ms"."""
    return "<1 ms" if ms < 1 else f"{round(ms):,} ms"


def stepper_html(steps: list[dict]) -> str:
    """steps: one dict per stage with name, state (pending/running/done), status, ms, summary, checks."""
    rows = []
    for i, s in enumerate(steps):
        key = s["state"] if s["state"] != "done" else (s.get("status") or "ok")
        color, icon_name = STATE_STYLE[key]
        ms = f'<span class="itd-ms">{esc(stage_time(s["ms"]))}</span>' if s.get("ms") is not None else ""
        checks = s.get("checks") or []
        details = ""
        if checks:
            is_open = " open" if any(c["action"] for c in checks) else ""
            details = (f'<details{is_open}><summary>{len(checks)} check{"s" if len(checks) != 1 else ""}</summary>'
                       f'<ul class="itd-checks">{"".join(_check_row(c) for c in checks)}</ul></details>')
        done = " itd-done" if s["state"] == "done" else ""
        rows.append(f"""<div class="itd-step{done}">
  <div><span class="itd-dot" style="color:{color}">{icon(icon_name, 15, color, 2.6)}</span></div>
  <div><div class="itd-step-title">{i + 1}. {esc(s["name"])}{ms}</div>
       <div class="itd-step-summary">{esc(s.get("summary", ""))}</div>{details}</div>
</div>""")
    return f'<div class="itd-stepper">{"".join(rows)}</div>'


def pending_steps(names: list[str]) -> list[dict]:
    return [{"name": n, "state": "pending", "summary": "Waiting"} for n in names]


def steps_from_result(result: dict) -> list[dict]:
    return [{"name": s["name"], "state": "done", "status": s["status"], "ms": s["ms"], "summary": s["summary"],
             "checks": s["checks"]} for s in result["stages"]]


# ---------------- the decision ----------------
def decision_banner(r: dict) -> str:
    d = r["decision"]
    s = DECISION_STYLE[d]
    f = r.get("fields") or {}
    po_info = r.get("po_info") or {}
    po = r.get("po_matched") or "None matched"
    if r.get("po_matched") and po_info.get("method") == "inferred":
        po += " (inferred)"
    elif r.get("po_matched") and po_info.get("method") == "email":
        po += " (from the email)"
    seconds = f"{r['duration_ms'] / 1000:.1f} s"
    meta = [chip(f"Confidence {r['confidence_level']} · {r['confidence']:.0%}", muted=True),
            chip(seconds, muted=True), chip(f"Run #{r['run_id']}", muted=True)]
    if r.get("email"):   # it arrived by email: say from whom
        meta.insert(0, chip(f"From email · {r['email'].get('sender') or 'unknown sender'}", muted=True,
                            icon_name="mail"))
    facts = [("Vendor", r.get("vendor_name") or f.get("vendor_name") or "Unknown"),
             ("Invoice no.", f.get("invoice_number") or "Not printed"),
             ("Amount", usd(f.get("total"))), ("Purchase order", po)]
    facts_html = "".join(f'<div class="itd-fact"><div class="itd-fact-label">{esc(k)}</div>'
                         f'<div class="itd-fact-value">{esc(v)}</div></div>' for k, v in facts)
    return f"""
<div class="itd-decision" style="background:{s['bg']};border-color:{s['border']}">
  <div class="itd-decision-top">
    <div class="itd-decision-label" style="color:{s['fg']}">
      <span class="itd-decision-icon" style="background:{s['fg']}">{icon(s['icon'], 18, '#ffffff', 2.8)}</span>{esc(s['label'])}
    </div>
    <div class="itd-meta">{''.join(meta)}</div>
  </div>
  <div class="itd-headline">{esc(r['headline'])}</div>
  <div class="itd-facts">{facts_html}</div>
</div>"""


def _bullets(items: list[str]) -> str:
    return '<ul class="itd-list">' + "".join(f"<li>{esc(m)}</li>" for m in items) + "</ul>"


def send_button(text: str, to: str) -> None:
    """Send to vendor: opens the person's own mail app with this email filled in. The app never sends it."""
    subject, body = compose.split_draft(text)
    tip = (f"Opens your email app with this email to {to}. Check it, then send." if to else
           "Opens your email app with this email. Add the vendor's address, then send.")
    st.link_button("Send to vendor", compose.mailto(to, subject, body), icon=":material/send:", help=tip)


def decision_card(r: dict, ap_email: str = "") -> None:
    """Banner, reasons, next action and, when the vendor is needed, the template email to send.
    ap_email: the company's AP address, so a colleague who forwarded the invoice isn't taken for the vendor."""
    st.markdown(decision_banner(r), unsafe_allow_html=True)
    s = DECISION_STYLE[r["decision"]]
    parts = []
    if r.get("reasons"):
        parts.append(f'<div class="itd-section">Why</div>{_bullets(r["reasons"])}')
    if r.get("other_flags"):
        parts.append(f'<div class="itd-section">Also flagged</div>{_bullets(r["other_flags"])}')
    parts.append(f'<div class="itd-section">Next action</div>'
                 f'<div class="itd-callout" style="border-color:{s["fg"]}">{esc(r["next_action"])}</div>')
    st.markdown("".join(parts), unsafe_allow_html=True)
    if vendor_reason(r):
        title = "Draft message to vendor" if r["decision"] == "REJECT" else "If you write to the vendor"
        st.markdown(f'<div class="itd-section">{title}</div>', unsafe_allow_html=True)
        st.code(template_email(r), language=None, wrap_lines=True)
        send_button(template_email(r), compose.vendor_address(r, ap_email))


def ai_read_panel(r: dict) -> None:
    """Which reader read the invoice, how, and what it cost."""
    ai = r.get("ai")
    if r.get("ai_notice"):  # the chosen AI reader couldn't be used (quota, daily limit, bad output): say why
        st.warning(r["ai_notice"], icon=":material/hourglass_top:")
    if not ai:
        st.markdown(chip("Rules reader + OCR (no AI)", muted=True), unsafe_allow_html=True)
        return
    cost = "free (cached)" if ai["cached"] else format_usd(ai["cost_usd"])
    items = [chip(ai["label"], icon_name="spark"), chip(INPUT_MODE_TEXT.get(ai["input_mode"], ai["input_mode"]), muted=True),
             chip(f"{ai['input_tokens']:,} in / {ai['output_tokens']:,} out tokens", muted=True),
             chip(f"Cost {cost}", muted=True), chip(f"{ai['latency_ms'] / 1000:.1f} s", muted=True)]
    if ai["cached"]:
        items.append(chip(f"Cached AI read from {nice_date(ai['created_at'])}", muted=True))
    st.markdown(" ".join(items), unsafe_allow_html=True)


def fields_view(r: dict) -> None:
    f = r["fields"]
    rows = [("Vendor (as printed)", f.get("vendor_name")), ("Vendor EIN", f.get("vendor_tax_id")),
            ("Billed to", f.get("bill_to")), ("Invoice number", f.get("invoice_number")),
            ("Invoice date", f.get("invoice_date")), ("Due date", f.get("due_date")),
            ("PO (as printed)", f.get("po_number") or "none printed"), ("PO matched", r.get("po_matched")),
            ("Subtotal", usd(f.get("subtotal"))), ("Sales tax", usd(f.get("tax_total"))), ("Total", usd(f.get("total"))),
            ("Bank account", f.get("bank_account")), ("Routing number", f.get("routing_number"))]
    table = pd.DataFrame(rows, columns=["Field", "Value"]).fillna("—").astype(str)
    st.dataframe(table, hide_index=True, width="stretch")
    if f.get("line_items"):
        st.markdown('<div class="itd-section">Line items</div>', unsafe_allow_html=True)
        st.dataframe(pd.DataFrame(f["line_items"]), hide_index=True, width="stretch")
    candidates = (r.get("po_info") or {}).get("candidates")
    if candidates:
        st.markdown('<div class="itd-section">PO candidates considered</div>', unsafe_allow_html=True)
        st.dataframe(pd.DataFrame(candidates), hide_index=True, width="stretch")


@st.cache_data(max_entries=32, show_spinner=False)
def first_page_image(pdf_bytes: bytes) -> bytes | None:
    """First page as a small image for previews (None if the file can't be rendered)."""
    try:
        return render_pages(pdf_bytes, dpi=80, max_pages=1)[0]
    except Exception:
        return None


def empty_state(text: str) -> None:
    st.markdown(f'<div class="itd-empty">{esc(text)}</div>', unsafe_allow_html=True)

