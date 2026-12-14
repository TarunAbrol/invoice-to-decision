"""Compare mode on the Process page: the same invoice through up to three AI models, plus the rules reader.

One summary per reader (decision, confidence, time, tokens, cost), then a fields table where values that
differ from the majority are highlighted, then one line saying whether the readers agree. Every reader
runs in its own temporary workspace, so comparing never changes the visitor's ledger or queue.
"""
from __future__ import annotations

import logging

import streamlit as st

from engine import compare
from engine.ai.catalogue import format_usd
from engine.config import Policy
from engine.reader import UnreadableDocument

from . import picker
from .components import card_title, decision_chip, empty_state, esc, inr
from .theme import icon


def _cell(key: str, value) -> str:
    if value is None:
        return "—"
    return inr(value) if key in compare.AMOUNT_FIELDS else str(value)


def fields_table_html(columns: list[dict], rows: list[dict]) -> str:
    """The fields table as HTML. Values come from invoices, so everything is escaped."""
    head = "".join(f"<th>{esc(c['label'])}</th>" for c in columns)
    body = []
    for row in rows:
        cells = "".join(f'<td class="{"itd-cmp-diff" if differs else ""}">{esc(_cell(row["key"], value))}</td>'
                        for value, differs in zip(row["values"], row["differs"]))
        label = row["label"][:1].upper() + row["label"][1:]
        body.append(f'<tr><th scope="row">{esc(label)}</th>{cells}</tr>')
    return (f'<div class="itd-cmp-wrap"><table class="itd-cmp"><thead><tr><th>Field</th>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def agreement_html(rows: list[dict]) -> str:
    line = compare.agreement_line(rows)
    agree = not compare.disagreements(rows)
    color, mark = ("#067647", icon("check", 16)) if agree else ("#b54708", icon("alert", 16))
    return f'<div class="itd-agree" style="color:{color}">{mark}{esc(line)}</div>'


def _fact(label: str, value: str) -> str:
    return (f'<div class="itd-fact"><div class="itd-fact-label">{esc(label)}</div>'
            f'<div class="itd-fact-value">{esc(value)}</div></div>')


def column_html(c: dict) -> str:
    """One reader's summary: name, decision, confidence, time, tokens and cost."""
    if c["model_id"] is None:
        tokens, cost = "No AI", "Free"
    elif c["input_tokens"] is None:           # the AI reader was unavailable and the rules reader stood in
        tokens, cost = "AI not used", "—"
    else:
        tokens = f"{c['input_tokens']:,} in / {c['output_tokens']:,} out"
        cost = "Free (cached)" if c["cached"] else format_usd(c["cost_usd"])
    facts = "".join([_fact("Confidence", f"{c['confidence']:.0%}"), _fact("Time", f"{c['seconds']:.1f} s"),
                     _fact("Tokens", tokens), _fact("Cost", cost)])
    notice = (f'<div class="itd-callout" style="border-color:#f79009;margin-top:.6rem">{esc(c["notice"])}</div>'
              if c.get("notice") else "")
    return (f'<div class="itd-cmp-col"><div class="itd-cmp-name">{esc(c["label"])}</div>'
            f'{decision_chip(c["decision"])}<div class="itd-cmp-facts">{facts}</div>{notice}</div>')


def _default_readers(choices: list[str]) -> list[str]:
    """The reader picked above plus the rules reader, or the first two choices."""
    current = st.session_state.get("model_id")
    if current in choices and current != picker.NONE:
        return [current, picker.NONE]
    return choices[:2]


def _run(pdf_bytes: bytes, name: str, policy: Policy, selected: list[str]) -> None:
    model_ids = [None if s == picker.NONE else s for s in selected]
    with st.status("Comparing readers...", expanded=False) as status:
        def progress(n: int, total: int, label: str) -> None:
            status.update(label=f"Reading with {label} ({n + 1} of {total})...")

        try:
            columns = compare.compare_runs(pdf_bytes, name, model_ids, fresh=st.session_state.get("fresh_read", False),
                                           policy=policy, on_progress=progress)
        except UnreadableDocument as e:
            status.update(label=str(e), state="error")
            return
        except Exception:                    # a bug must never show a visitor a traceback
            logging.getLogger(__name__).exception("Compare failed for %s", name)
            status.update(label="Something went wrong while comparing. Nothing was approved; try again.",
                          state="error")
            return
        status.update(label=f"Compared {len(columns)} readers on {name}", state="complete")
    st.session_state["compare"] = {"name": name, "columns": columns}


def render(pdf_bytes: bytes | None, name: str | None, policy: Policy, go: bool) -> None:
    with st.container(key="card-compare"):
        card_title("Compare readers", step=2)
        choices = picker.reader_choices()
        if len(choices) < 2:
            empty_state("Compare mode needs at least one AI model configured on this server.")
            return
        selected = st.multiselect("Readers to compare", choices, default=_default_readers(choices),
                                  key="compare_readers", format_func=picker.option_label, max_selections=4,
                                  help="Up to 3 AI models. Add the rules reader to see what OCR alone gets.")
        ai_count = sum(s != picker.NONE for s in selected)
        if go and pdf_bytes:
            if len(selected) < 2:
                st.warning("Pick at least two readers to compare.", icon=":material/info:")
            elif ai_count > compare.MAX_AI_MODELS:
                st.warning("Pick at most 3 AI models.", icon=":material/info:")
            else:
                _run(pdf_bytes, name, policy, selected)

        result = st.session_state.get("compare")
        if not result:
            empty_state("Pick an invoice and the readers, then press Compare readers.")
            return
        columns = result["columns"]
        st.caption(f"Results for {result['name']}. Each reader ran on fresh demo data; your workspace is unchanged.")
        for col, c in zip(st.columns(len(columns)), columns):
            with col:
                st.markdown(column_html(c), unsafe_allow_html=True)
        rows = compare.field_rows(columns)
        st.markdown(fields_table_html(columns, rows) + agreement_html(rows), unsafe_allow_html=True)
