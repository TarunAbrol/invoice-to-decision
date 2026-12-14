"""The AI reader picker: which model reads the invoice.

Readers are grouped by family (Claude, OpenAI, Gemini, DeepSeek, Free models), then "None (rules + OCR, no
AI)". Each shows its cost per invoice, typical seconds and tested score. Only models that passed the
accuracy evaluation are listed (untested ones only with SHOW_UNTESTED=true). The choice lives in
st.session_state["model_id"]; the Process-tab picker and the sidebar copy stay in step.
"""
from __future__ import annotations

import streamlit as st

from engine import shared
from engine.ai import cache, catalogue
from engine.ai.base import ModelSpec, Usage

from .components import nice_date

NONE = "none"
NONE_LABEL = "None (rules + OCR, no AI)"


def _family_rank(spec: ModelSpec) -> int:
    order = catalogue.FAMILY_ORDER
    return order.index(spec.family) if spec.family in order else len(order)


def reader_choices() -> list[str]:
    listed = sorted(catalogue.listed_models(), key=_family_rank)
    experimental = sorted(catalogue.experimental_models(), key=_family_rank)
    return [m.id for m in listed] + [m.id for m in experimental] + [NONE]


def selected_model_id() -> str | None:
    """The chosen catalogue id, or None for the rules reader."""
    choice = st.session_state.get("model_id", NONE)
    return None if choice == NONE else choice


def reader_label(model_id: str | None) -> str:
    if not model_id or model_id == NONE:
        return "Rules + OCR"
    spec = catalogue.get_spec(model_id)
    return spec.label if spec else model_id


def _option_label(model_id: str) -> str:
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
    st.session_state["model_id"] = st.session_state[widget_key]


def _prepare(widget_key: str) -> list[str]:
    """Choices for this run, with the widget showing the shared selection."""
    choices = reader_choices()
    if st.session_state.get("model_id") not in choices:
        st.session_state["model_id"] = catalogue.default_model_id() or NONE
    st.session_state[widget_key] = st.session_state["model_id"]
    return choices


def reader_picker() -> None:
    """The main picker (top of the Process tab): a menu button listing every reader with its badges."""
    choices = _prepare("picker_main")
    current = st.session_state["model_id"]
    with st.popover(f"AI reader: {reader_label(current if current != NONE else None)}", icon=":material/auto_awesome:",
                    width="stretch"):
        st.radio("Choose who reads the invoice", choices, key="picker_main", format_func=_option_label,
                 captions=["  ·  ".join(badges(c)) for c in choices], on_change=_sync, args=("picker_main",))
        st.caption("The AI only reads the invoice. The rules make every decision, and the rules reader "
                   "always runs as a cross-check.")
        if choices == [NONE]:
            st.caption("No AI reader is configured on this server yet.")


def sidebar_picker() -> None:
    """A compact copy of the picker for the sidebar."""
    choices = _prepare("picker_sidebar")
    st.selectbox("AI reader", choices, key="picker_sidebar", format_func=_option_label,
                 on_change=_sync, args=("picker_sidebar",))


def selected_badges() -> list[str]:
    return badges(st.session_state.get("model_id", NONE))
