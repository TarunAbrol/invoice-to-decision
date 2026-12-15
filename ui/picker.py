"""The AI reader picker: which model reads the invoice.

Readers are grouped by family (Claude, OpenAI, Gemini, DeepSeek, Free models), then untested models (only
with SHOW_UNTESTED=true), then "None (rules + OCR, no AI)". Each shows its cost per invoice, typical seconds and tested score. Only models that passed the
accuracy evaluation are listed (untested ones only with SHOW_UNTESTED=true). The choice lives in
st.session_state["model_id"]; the Process-tab picker and the sidebar copy stay in step.
"""
from __future__ import annotations

import streamlit as st

from engine import shared
from engine.ai import cache, catalogue, limits
from engine.ai.base import ModelSpec, Usage

from .components import esc, nice_date

NONE = "none"
NONE_LABEL = "None (rules + OCR, no AI)"
NO_AI_GROUP = "No AI"
EXPERIMENTAL_GROUP = "Experimental (not yet tested)"


def _family_rank(spec: ModelSpec) -> int:
    order = catalogue.FAMILY_ORDER
    return order.index(spec.family) if spec.family in order else len(order)


def picker_groups() -> list[tuple[str, list[str]]]:
    """(group title, model ids): families in the fixed order, then untested models, then no AI.
    Models hidden today after repeated quota errors are already left out by the catalogue."""
    groups: dict[str, list[str]] = {}
    for spec in sorted(catalogue.listed_models(), key=_family_rank):
        groups.setdefault(spec.family, []).append(spec.id)
    experimental = [m.id for m in sorted(catalogue.experimental_models(), key=_family_rank)]
    if experimental:
        groups[EXPERIMENTAL_GROUP] = experimental
    groups[NO_AI_GROUP] = [NONE]
    return list(groups.items())


def reader_choices() -> list[str]:
    return [model_id for _, ids in picker_groups() for model_id in ids]


def selected_model_id() -> str | None:
    """The chosen catalogue id, or None for the rules reader."""
    choice = st.session_state.get("model_id", NONE)
    return None if choice == NONE else choice


def reader_label(model_id: str | None) -> str:
    if not model_id or model_id == NONE:
        return "Rules + OCR"
    spec = catalogue.get_spec(model_id)
    return spec.label if spec else model_id


def option_label(model_id: str) -> str:
    if model_id == NONE:
        return NONE_LABEL
    spec = catalogue.get_spec(model_id)
    if spec is None:
        return model_id
    tags = []
    if model_id == catalogue.default_model_id():
        tags.append("Recommended")
    if not spec.passed_eval:
        tags.append("Experimental, not yet tested")
    return spec.label + (f"  ·  {' · '.join(tags)}" if tags else "")


def badges(model_id: str) -> list[str]:
    """Cost per invoice, typical seconds and tested score, from the latest evaluation and reads."""
    if model_id == NONE:
        stats = shared.latest_eval(NONE)
        out = ["Free", "Instant"]
        if stats:
            out.append(f"Tested {stats['correct_total']}/{stats['n_total']}")
        return out
    spec = catalogue.get_spec(model_id)
    if spec is None:
        return []
    stats = shared.latest_eval(model_id)
    usage = None
    if stats and stats.get("input_tokens_per_invoice"):
        usage = Usage(stats["input_tokens_per_invoice"], stats["output_tokens_per_invoice"])
    out = [catalogue.cost_badge(spec, usage or cache.last_usage(model_id))]
    if stats and stats.get("median_seconds") is not None:
        out.append(f"~{stats['median_seconds']:.1f} s/invoice")
    if spec.passed_eval:
        score = f" {stats['correct_total']}/{stats['n_total']}" if stats else ""
        out.append(f"Tested{score} · {nice_date(spec.passed_eval)}")
    else:
        out.append("Not yet tested")
    return out


def _sync(widget_key: str) -> None:
    if st.session_state[widget_key] is not None:   # group radios that don't hold the choice show None
        st.session_state["model_id"] = st.session_state[widget_key]


def _prepare(widget_key: str | None = None) -> list[str]:
    """Choices for this run, with the widget showing the shared selection. If the chosen model was hidden
    for the day after repeated quota errors, switch to the default and say so."""
    choices = reader_choices()
    current = st.session_state.get("model_id")
    if current not in choices:
        fallback = catalogue.default_model_id() or NONE
        if current and current != NONE and limits.hidden_today(current):
            st.session_state["picker_notice"] = (
                f"{reader_label(current)} hit its quota limit several times today, so it's hidden until "
                f"tomorrow. Switched to {reader_label(None if fallback == NONE else fallback)}.")
        st.session_state["model_id"] = fallback
    if widget_key:
        st.session_state[widget_key] = st.session_state["model_id"]
    return choices


def _group_key(title: str) -> str:
    return "picker_group_" + "".join(ch if ch.isalnum() else "_" for ch in title.lower())


def reader_picker() -> None:
    """The main picker (top of the Process page): a menu button listing readers by family, with badges."""
    choices = _prepare()
    current = st.session_state["model_id"]
    notice = st.session_state.pop("picker_notice", None)
    if notice:
        st.toast(notice, icon=":material/hourglass_top:")
    with st.popover(f"AI reader: {reader_label(current if current != NONE else None)}", icon=":material/auto_awesome:",
                    width="stretch"):
        for title, ids in picker_groups():
            key = _group_key(title)
            st.session_state[key] = current if current in ids else None
            st.markdown(f'<div class="itd-section">{esc(title)}</div>', unsafe_allow_html=True)
            st.radio(title, ids, key=key, format_func=option_label, label_visibility="collapsed",
                     captions=["  ·  ".join(badges(c)) for c in ids], on_change=_sync, args=(key,))
        st.caption("AI readers extract the invoice fields. Every decision is made by the rules, and the rules "
                   "reader always runs as a cross-check.")
        if choices == [NONE]:
            st.caption("No AI reader is configured on this server yet.")


def sidebar_picker() -> None:
    """A compact copy of the picker for the sidebar."""
    choices = _prepare("picker_sidebar")
    st.selectbox("AI reader", choices, key="picker_sidebar", format_func=option_label,
                 on_change=_sync, args=("picker_sidebar",))


def selected_badges() -> list[str]:
    return badges(st.session_state.get("model_id", NONE))
