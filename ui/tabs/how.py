"""How it works: where invoices come from, the seven stages, how a decision is chosen, how confidence is scored, every rule in plain
English, and how the AI fits in. The confidence figures come from the engine itself, so this page can't
drift from what the pipeline does.
"""
from __future__ import annotations

import streamlit as st

from engine import pipeline

from ..components import card_title, decision_chip, esc

AI_LINE = "AI models extract the invoice fields. Every decision is made by the rules."

# The four edge cases the process was designed around: realistic, costly when missed, and each one needs the process
# to behave differently from the happy path. Each names the samples that show it.
EDGE_CASES = [
    {"title": "One PO split across invoices, and the second one overshoots",
     "samples": ["03_northwind_cars_partial_bill.pdf", "04_northwind_cars_over_billing.pdf"],
     "scenario": "Northwind bills PO-2026-0015 in parts. The PO is already 65% billed; invoice 03 fits in what is "
                 "left, then invoice 04 bills more coupes than remain.",
     "why": "Each invoice looks fine on its own. Only the running balance of the PO shows the overspend.",
     "what": "03 is approved and consumes the PO. 04 goes to Review with the exact amount over, and an Approve "
             "partial option that pays only what is left on the PO."},
    {"title": "A scan with no PO number, and two open POs it could belong to",
     "samples": ["06_graphic_design_scanned_no_po.pdf"],
     "scenario": "Graphic Design Institute sends a scanned invoice that prints no PO. The supplier has two open POs.",
     "why": "Guessing the wrong PO pays against the wrong budget and leaves the right one open.",
     "what": "OCR reads the scan; the PO is inferred from the amount and items only when one PO clearly beats the "
             "other. The decision says \"PO inferred\" and confidence drops. Without a clear winner, a person picks."},
    {"title": "The bank account on the invoice isn't the one on file",
     "samples": ["07_northwind_cars_bank_changed.pdf"],
     "scenario": "A Northwind invoice says \"please note our new bank account details\", with a different account "
                 "and routing number.",
     "why": "Changed bank details are the most common payment fraud: one payment to the wrong account is lost.",
     "what": "Hold: nothing is paid. The next action is to call the supplier on the number in the vendor master, "
             "not one on the invoice, and releasing it needs a reason and confirmation of that call."},
    {"title": "A duplicate in disguise",
     "samples": ["05_litware_scanned_duplicate.pdf"],
     "scenario": "Litware re-sends an invoice that was already paid, as a scan, with the number written LIT-2026-254 "
                 "instead of LIT-2026-0254.",
     "why": "Duplicates get paid twice when the file is new and the number is written differently.",
     "what": "Invoice numbers are normalised before the ledger is searched, so it is caught as an exact duplicate: "
             "Reject, with an email telling the supplier it was already processed."},
]


def _edge_cases() -> None:
    with st.container(key="card-how-edges"):
        card_title("Edge cases it was built for")
        for n, case in enumerate(EDGE_CASES, 1):
            samples = " then ".join(f"sample {s[:2]}" for s in case["samples"])
            st.markdown(f"**{n}. {case['title']}** · try {samples}\n\n"
                        f"- **Scenario:** {case['scenario']}\n- **Why it matters:** {case['why']}\n"
                        f"- **What the process does:** {case['what']}")

STAGES_DOT = """
digraph {
  rankdir=TB; bgcolor="transparent"; nodesep=0.25; ranksep=0.22;
  node [shape=box, style="rounded,filled", fillcolor="#ffffff", color="#d0d5dd", fontname="Helvetica",
        fontsize=11, fontcolor="#101828", width=3.4, margin="0.16,0.07"];
  edge [color="#98a2b3", arrowsize=0.6];
  read [label="1. Read document\\ntext layer; OCR for scanned pages"];
  extract [label="2. Extract fields\\nAI reader (optional) + rules reader"];
  validate [label="3. Validate invoice\\narithmetic, sales tax, EIN, dates"];
  vendor [label="4. Verify vendor & bank\\nagainst the vendor master"];
  dup [label="5. Check duplicates\\nagainst the AP ledger"];
  po [label="6. Match purchase order\\nPO balance and tolerance"];
  decide [label="7. Decide\\nHOLD > REJECT > REVIEW > APPROVE", fillcolor="#eef4ff", color="#2457d6"];
  read -> extract -> validate -> vendor -> dup -> po -> decide;
}
"""

DECISION_MEANING = {
    "HOLD": "Do not pay: a fraud signal, such as bank details that differ from the vendor master.",
    "REJECT": "Send it back to the vendor (a duplicate, or errors only the vendor can fix). The app drafts the email; "
              "Send to vendor opens it in your mail app.",
    "REVIEW": "A person must look. The app says what to look at and suggests options.",
    "APPROVE": "Everything checks out. Added to the ledger and scheduled for payment.",
}

# An arithmetic error on a clean PDF is the vendor's; on an OCR read or a disputed read it may be ours.
UNCERTAIN_READ = "REJECT; REVIEW if read by OCR or the readers disagree"

# Every check, grouped by stage: what it looks at, and what happens when it fails.
RULES = {
    "Read and extract": [
        ("Readable", "Every page could be read: from its text layer, with OCR, or by an AI reader.", "REVIEW"),
        ("Readers agree", "The AI and rules readers agree on the invoice number, PO and amounts.", "REVIEW"),
    ],
    "Validate invoice": [
        ("Required fields", "Invoice number, date, total and the vendor's identity are present.", "REVIEW"),
        ("Vendor EIN", "The EIN, when printed, has a valid format and IRS prefix (a typo, misread or fake "
                       "fails).", "REVIEW"),
        ("Billed to us", "Our company is the customer on the invoice, not someone else.", "REVIEW"),
        ("Line items add up", "The lines sum to the subtotal.", UNCERTAIN_READ),
        ("Sales tax", "Sales tax is 15% of the subtotal.", UNCERTAIN_READ),
        ("Total adds up", "Subtotal plus sales tax equals the total.", UNCERTAIN_READ),
        ("Invoice date", "Not in the future and not older than the policy allows.", "REVIEW"),
    ],
    "Verify vendor & bank": [
        ("Known vendor", "The EIN is in the vendor master, or (with no EIN printed) the name is. A known "
                         "name with a different EIN is possible impersonation.", "REVIEW, or HOLD for impersonation"),
        ("Approved vendor", "The vendor is approved for payment.", "REVIEW"),
        ("Bank details", "The bank account and routing number match the vendor master.", "HOLD"),
    ],
    "Check duplicates": [
        ("Duplicate check", "No earlier invoice from this vendor with the same number written any way "
                            "(LIT-2026-179 = LIT-2026-0179).", "REJECT"),
        ("Possible re-billing", "No earlier invoice with the same amount within a few days.", "REVIEW"),
    ],
    "Match purchase order": [
        ("Purchase order", "The printed PO exists and is this vendor's. With none printed: the one PO of this "
                           "vendor's that the email names, or else one open PO that clearly fits the amount "
                           "and items (inferred).", "REVIEW"),
        ("PO status", "The PO is still open.", "REVIEW"),
        ("Amount vs PO", "What was billed before plus this invoice stays within the PO value plus "
                         "tolerance.", "REVIEW, with an approve-partial option"),
    ],
}


def _priority_html() -> str:
    rows = "".join(f"<tr><td>{decision_chip(d)}</td><td>{esc(DECISION_MEANING[d])}</td></tr>"
                   for d in sorted(pipeline.PRIORITY, key=pipeline.PRIORITY.get, reverse=True))
    return f'<table class="itd-how">{rows}</table>'


def _confidence_html() -> str:
    rows = "".join(f"<tr><td>{esc(label)}</td><td class='itd-num'>×{factor:g}</td></tr>"
                   for label, factor in pipeline.CONFIDENCE_FACTORS)
    return f'<table class="itd-how"><tr><th>When</th><th>Confidence</th></tr>{rows}</table>'


def _rules_html(checks: list[tuple[str, str, str]]) -> str:
    rows = "".join(f"<tr><td><b>{esc(name)}</b></td><td>{esc(what)}</td><td>{esc(outcome)}</td></tr>"
                   for name, what, outcome in checks)
    cols = '<colgroup><col class="itd-col-check"><col><col class="itd-col-outcome"></colgroup>'  # same for every stage
    return (f'<table class="itd-how itd-rules">{cols}<tr><th>Check</th><th>What it looks at</th><th>If it fails</th>'
            f'</tr>{rows}</table>')


INTAKE = (
    "- **Email.** Vendors keep sending invoices to your AP mailbox. Forward them automatically to your goodinvoice "
    "address (Process invoice → Email shows how), then click Check mail: each PDF attached is kept with the "
    "sender, the subject and any PO the email names.\n"
    "- **Upload** a PDF, or pick a sample invoice.\n"
    "- **Any PDF.** Each page is read from its text layer. A page that is only a picture, a scanned page, is read "
    "with OCR. One PDF can have both, such as a typed cover letter followed by a scanned invoice.\n"
    "- **A PO from the email.** When the invoice prints no PO and the email names exactly one of this vendor's "
    "POs, that PO is matched, and confidence drops as it does for an inferred PO.")


def render() -> None:
    _edge_cases()
    with st.container(key="card-how-intake"):
        card_title("Where invoices come from")
        st.markdown(INTAKE)
    left, right = st.columns([0.42, 0.58], gap="medium")
    with left, st.container(key="card-how-stages"):
        card_title("Seven stages")
        st.graphviz_chart(STAGES_DOT, width="stretch")
    with right:
        with st.container(key="card-how-decide"):
            card_title("How the decision is chosen")
            st.markdown("Every check that fails asks for an action. The strongest action wins: a fraud signal "
                        "always beats a vendor error, which beats a request for review.")
            st.markdown(_priority_html(), unsafe_allow_html=True)
        with st.container(key="card-how-confidence"):
            card_title("Read confidence")
            st.markdown(f"Confidence starts at 100% and is multiplied down for each reason to doubt the read. "
                        f"An invoice that would be approved goes to review instead when confidence is below "
                        f"{pipeline.MIN_CONFIDENCE:.0%}.")
            st.markdown(_confidence_html(), unsafe_allow_html=True)
            st.caption(f"High: {pipeline.HIGH_CONFIDENCE:.0%} or more. Medium: {pipeline.MEDIUM_CONFIDENCE:.0%} or "
                       f"more. Low: below that.")
    with st.container(key="card-how-ai"):
        card_title("Where the AI fits")
        st.markdown(f"**{AI_LINE}**")
        st.markdown(
            "- An AI model reads the invoice (the PDF, page images or text) into a strict set of fields. Its "
            "output is validated against a schema, gets one chance to correct itself, and is cross-checked "
            "against the rules reader: if the two disagree on the number, PO or amounts, the invoice goes to review.\n"
            "- If the AI is unavailable, out of quota or returns something invalid, the rules reader is used "
            "and the run says why. A run never fails because of the AI.\n"
            "- The AI never approves, rejects or holds anything. It can also draft a vendor email (checked so it "
            "only uses figures from the invoice) and suggest a PO for a reviewer to accept (checked by the rules).\n"
            "- Models are listed in `config/models.toml`: adding one is one block of settings. Each is scored on "
            "Settings → Model accuracy before visitors see it.")
    with st.container(key="card-how-rules"):
        card_title("Every rule, in plain English")
        for stage, checks in RULES.items():
            st.markdown(f'<div class="itd-section">{esc(stage)}</div>', unsafe_allow_html=True)
            st.markdown(_rules_html(checks), unsafe_allow_html=True)
    st.caption("Sample data: Microsoft Wide World Importers (MIT licence).")
