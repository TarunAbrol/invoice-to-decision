"""Visual design: colours per decision, icons, and the stylesheet. Fonts and base colours are in
.streamlit/config.toml; this adds what Streamlit's theme can't express (cards, chips, the stage stepper).

Cards: give a container a key starting with "card" (st.container(key="card-...")) and it gets the white
card style. Streamlit adds the key as a CSS class, which is what the stylesheet targets.
"""
from __future__ import annotations

import streamlit as st

# Decision colours: text, background, border. HOLD has its own hue so a fraud block never looks like a
# routine rejection.
DECISION_STYLE = {
    "APPROVE": {"fg": "#067647", "bg": "#ecfdf3", "border": "#abefc6", "label": "Approved", "icon": "check"},
    "REVIEW": {"fg": "#b54708", "bg": "#fffaeb", "border": "#fedf89", "label": "Needs review", "icon": "alert"},
    "REJECT": {"fg": "#b42318", "bg": "#fef3f2", "border": "#fecdca", "label": "Rejected", "icon": "x"},
    "HOLD": {"fg": "#5925dc", "bg": "#f4f3ff", "border": "#d9d6fe", "label": "On hold: fraud check", "icon": "lock"},
}
DECISION_ORDER = ["APPROVE", "REVIEW", "REJECT", "HOLD"]
DECISION_COLORS = [DECISION_STYLE[d]["fg"] for d in DECISION_ORDER]

# Stage and check states -> colour and icon.
STATE_STYLE = {
    "pending": ("#98a2b3", "circle"), "running": ("#2457d6", "spinner"), "ok": ("#067647", "check"),
    "warn": ("#b54708", "alert"), "REVIEW": ("#b54708", "alert"), "REJECT": ("#b42318", "x"),
    "HOLD": ("#5925dc", "lock"), "APPROVE": ("#067647", "check"),
}

_PATHS = {
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "x": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "alert": '<line x1="12" y1="7" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "circle": '<circle cx="12" cy="12" r="4"/>',
    "spinner": '<path d="M21 12a9 9 0 1 1-6.2-8.6"/>',
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><polyline points="14 3 14 8 19 8"/>'
            '<polyline points="9 15 11 17 15 13"/>',
    "spark": '<path d="M12 3l1.9 5.6L19.5 10l-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.4z"/>',
}


def icon(name: str, size: int = 16, color: str = "currentColor", stroke: float = 2.4) -> str:
    """A small inline SVG icon (stroke style)."""
    spin = ' class="itd-spin"' if name == "spinner" else ""
    return (f'<svg{spin} width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{_PATHS[name]}</svg>')


CSS = """
<style>
:root { --itd-ink:#101828; --itd-muted:#667085; --itd-line:#e4e7ec; --itd-card:#ffffff; --itd-primary:#2457d6; }
.block-container { padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1320px; }
[data-testid="stHeader"] { background: transparent; }
h1, h2, h3 { letter-spacing: -0.01em; }

/* cards: containers keyed "card-..." */
[class*="st-key-card"] { background: var(--itd-card); border: 1px solid var(--itd-line); border-radius: 14px;
  padding: 1.05rem 1.15rem 1.15rem; box-shadow: 0 1px 2px rgba(16,24,40,.04); }
.itd-card-title { font-size: .78rem; font-weight: 600; letter-spacing: .06em; text-transform: uppercase;
  color: var(--itd-muted); margin: 0 0 .55rem; display: flex; align-items: center; gap: .45rem; }
.itd-card-title .itd-step-no { background: #eef4ff; color: var(--itd-primary); border-radius: 999px;
  width: 20px; height: 20px; display: inline-flex; align-items: center; justify-content: center; font-size: .72rem; }

/* product header */
.itd-header { display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap;
  background: var(--itd-card); border: 1px solid var(--itd-line); border-radius: 14px; padding: .8rem 1.1rem;
  margin-bottom: .9rem; box-shadow: 0 1px 2px rgba(16,24,40,.04); }
.itd-brand { display: flex; align-items: center; gap: .75rem; }
.itd-logo { width: 38px; height: 38px; border-radius: 10px; display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, #2457d6 0%, #5b8def 100%); color: #fff; }
.itd-name { font-weight: 700; font-size: 1.08rem; color: var(--itd-ink); line-height: 1.2; }
.itd-tagline { font-size: .8rem; color: var(--itd-muted); }
.itd-header-chips { display: flex; gap: .45rem; flex-wrap: wrap; }

/* chips */
.itd-chip { display: inline-flex; align-items: center; gap: .35rem; border-radius: 999px; padding: .18rem .62rem;
  font-size: .78rem; font-weight: 600; border: 1px solid var(--itd-line); background: #f9fafb; color: #344054;
  white-space: nowrap; }
.itd-chip-muted { font-weight: 500; color: var(--itd-muted); }
.itd-chip-strong { font-size: .9rem; padding: .3rem .8rem; }

/* stage stepper */
.itd-stepper { position: relative; }
.itd-step { display: grid; grid-template-columns: 30px 1fr; gap: .7rem; position: relative; padding-bottom: .85rem; }
.itd-step:not(:last-child)::before { content: ""; position: absolute; left: 14px; top: 30px; bottom: 2px; width: 2px;
  background: var(--itd-line); }
.itd-step.itd-done:not(:last-child)::before { background: #d0d5dd; }
.itd-dot { width: 30px; height: 30px; border-radius: 999px; display: flex; align-items: center; justify-content: center;
  background: #fff; border: 2px solid currentColor; }
.itd-step-title { font-weight: 600; color: var(--itd-ink); font-size: .93rem; line-height: 30px; }
.itd-ms { color: var(--itd-muted); font-weight: 500; font-size: .78rem; margin-left: .35rem; }
.itd-step-summary { color: #475467; font-size: .86rem; margin-top: -.15rem; }
.itd-step details { margin-top: .35rem; }
.itd-step summary { cursor: pointer; color: var(--itd-primary); font-size: .8rem; font-weight: 600; }
.itd-checks { list-style: none; padding: .35rem 0 0; margin: 0; }
.itd-checks li { display: grid; grid-template-columns: 18px 1fr; gap: .45rem; font-size: .84rem; color: #344054;
  padding: .22rem 0; }
.itd-spin { animation: itd-rotate 0.9s linear infinite; }
@keyframes itd-rotate { to { transform: rotate(360deg); } }

/* decision banner */
.itd-decision { border-radius: 14px; padding: 1rem 1.15rem; border: 1px solid; margin-bottom: .2rem;
  container-type: inline-size; }
.itd-decision-top { display: flex; align-items: center; justify-content: space-between; gap: .6rem; flex-wrap: wrap; }
.itd-decision-label { display: flex; align-items: center; gap: .55rem; font-size: 1.35rem; font-weight: 700; }
.itd-decision-icon { width: 34px; height: 34px; border-radius: 999px; display: flex; align-items: center;
  justify-content: center; color: #fff; }
.itd-headline { font-size: .98rem; color: var(--itd-ink); margin-top: .5rem; }
.itd-meta { display: flex; gap: .4rem; flex-wrap: wrap; }
.itd-facts { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(0, 1.1fr) minmax(0, 1fr) minmax(0, 1.2fr); gap: .6rem; margin-top: .85rem; }
/* in a narrow column (beside the stage timeline) the four facts go two by two */
@container (max-width: 560px) { .itd-facts { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.itd-fact { background: rgba(255,255,255,.75); border: 1px solid rgba(16,24,40,.06); border-radius: 10px; padding: .5rem .65rem; }
.itd-fact-label { font-size: .7rem; text-transform: uppercase; letter-spacing: .05em; color: var(--itd-muted); font-weight: 600; }
.itd-fact-value { font-size: .92rem; font-weight: 600; color: var(--itd-ink); overflow-wrap: anywhere; }
.itd-callout { border-left: 4px solid; border-radius: 8px; padding: .65rem .85rem; background: #f9fafb; font-size: .9rem;
  color: var(--itd-ink); }
.itd-list { margin: .1rem 0 .4rem 1.1rem; padding: 0; font-size: .9rem; color: #344054; }
.itd-section { font-weight: 600; font-size: .86rem; color: var(--itd-ink); margin: .75rem 0 .3rem; }
.itd-empty { text-align: center; color: var(--itd-muted); padding: 2.2rem 1rem; font-size: .92rem; }

/* compare mode */
.itd-cmp-col { border: 1px solid var(--itd-line); border-radius: 12px; padding: .75rem .85rem; background: #fcfcfd; }
.itd-cmp-name { font-weight: 600; color: var(--itd-ink); margin-bottom: .45rem; overflow-wrap: anywhere; }
.itd-cmp-facts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .4rem; margin-top: .6rem; }
.itd-cmp-wrap { overflow-x: auto; margin-top: .9rem; border: 1px solid var(--itd-line); border-radius: 10px; background: #fff; }
table.itd-cmp { width: 100%; border-collapse: collapse; font-size: .88rem; }
table.itd-cmp th, table.itd-cmp td { padding: .45rem .7rem; border-bottom: 1px solid var(--itd-line); text-align: left;
  overflow-wrap: anywhere; }
table.itd-cmp thead th { background: #f9fafb; font-size: .72rem; text-transform: uppercase; letter-spacing: .04em;
  color: var(--itd-muted); }
table.itd-cmp tbody th { font-weight: 600; color: #344054; white-space: nowrap; }
table.itd-cmp tr:last-child th, table.itd-cmp tr:last-child td { border-bottom: none; }
td.itd-cmp-diff { background: #fffaeb; color: #93370d; font-weight: 600; box-shadow: inset 3px 0 0 #f79009; }
.itd-agree { display: flex; align-items: center; gap: .45rem; margin-top: .7rem; font-weight: 600; font-size: .92rem; }

/* how it works */
table.itd-how { width: 100%; border-collapse: collapse; font-size: .88rem; margin: .2rem 0 .4rem;
  border: 1px solid var(--itd-line); border-radius: 10px; overflow: hidden; background: #fff; }
table.itd-how th, table.itd-how td { padding: .45rem .7rem; border-bottom: 1px solid var(--itd-line); text-align: left;
  vertical-align: top; overflow-wrap: break-word; }
table.itd-how th { background: #f9fafb; font-size: .72rem; text-transform: uppercase; letter-spacing: .04em;
  color: var(--itd-muted); }
table.itd-how tr:last-child td { border-bottom: none; }
table.itd-how td:first-child { white-space: nowrap; width: 1%; }
table.itd-rules { table-layout: fixed; }
col.itd-col-check { width: 22%; }
col.itd-col-outcome { width: 27%; }
table.itd-rules td:first-child { white-space: normal; width: auto; }
table.itd-how td.itd-num { font-variant-numeric: tabular-nums; font-weight: 600; white-space: nowrap; width: 1%; }

/* footer */
.itd-footer { margin-top: 2.2rem; padding-top: .9rem; border-top: 1px solid var(--itd-line); color: var(--itd-muted);
  font-size: .8rem; display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }

@media (max-width: 720px) {
  .block-container { padding-left: .8rem; padding-right: .8rem; padding-top: .8rem; }
  .itd-facts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .itd-decision-label { font-size: 1.15rem; }
  [class*="st-key-card"] { padding: .85rem .8rem; }
  table.itd-how { font-size: .8rem; }
  table.itd-how th, table.itd-how td { padding: .4rem .45rem; }
  table.itd-how td:first-child { white-space: normal; }
  col.itd-col-check { width: 31%; }
  col.itd-col-outcome { width: 25%; }
}
</style>
"""


def apply() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
