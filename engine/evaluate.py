"""Accuracy evaluation: how well each reader does on the 14 labelled sample invoices.

For one reader (None = rules + OCR, or a catalogue model id): process samples 01 -> 14 in order in a
temporary workspace with today pinned to the fixtures' scenario date, then compare each decision with
fixtures/expected_results.json and each field with fixtures/golden_fields.json. The costly error is a
false approval (the right answer was not APPROVE, the reader's run approved it); it should be 0.

With assist=True an AI model is also scored on the two AI helpers (engine/ai/assist.py): email drafts for the
invoices that need the vendor must pass the fact check, and the PO it suggests for the invoices the rules
reader can't match to a PO (sample 11) must be the right one.

    python -m engine.evaluate --reader none
    python -m engine.evaluate --reader claude-haiku [--fresh] [--assist]
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import statistics
import sys
import time
from datetime import date
from functools import lru_cache

from . import shared, store, workspace
from .ai import assist as ai_assist
from .ai import catalogue
from .ai.base import AIQuotaError
from .ai.reader import read_with_ai
from .config import INVOICES, ROOT
from .parse import norm_po, same_company
from .pipeline import run
from .reader import read_pdf

FIXTURES = ROOT / "fixtures"
RULES_LABEL = "Rules + OCR (no AI)"
RATE_LIMIT_WAITS = (15, 45)   # seconds to wait before each retry after a rate-limit error (free tiers)
AMOUNT_SLACK = 0.05           # dollars
FIELD_NAMES = ["vendor_name", "vendor_tax_id", "bill_to", "invoice_number", "invoice_date", "due_date",
               "po_number", "subtotal", "tax_total", "total", "tax_inclusive", "bank_account", "routing_number",
               "bank_change_notice", "line_items"]
AMOUNTS = {"subtotal", "tax_total", "total"}
FLAGS = {"tax_inclusive", "bank_change_notice"}


# ---------------- the labelled test set ----------------
def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def expected_results() -> tuple[dict, ...]:
    """One entry per sample, in processing order (01 -> 14)."""
    return tuple(sorted(_fixture("expected_results.json")["results"], key=lambda r: r["file"]))


def scenario_today() -> date:
    return date.fromisoformat(_fixture("expected_results.json")["scenario_today"])


@lru_cache(maxsize=1)
def _golden_by_file() -> dict:
    return {g["file"]: g["fields"] for g in _fixture("golden_fields.json")["invoices"]}


def golden_fields(file: str) -> dict:
    """What is printed on one sample, in the engine's field shape (PO key renamed, tax rates as fractions)."""
    f = copy.deepcopy(_golden_by_file()[file])
    f["po_number"] = f.pop("po_number_printed", None)
    for t in f["tax_lines"]:
        t["rate"] = t["rate"] / 100 if t.get("rate") is not None else None
    f["vendor_tax_id_repaired"] = False
    f["source"] = "golden"
    return f


# ---------------- scoring ----------------
def _letters(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _field_right(name: str, got, want) -> bool:
    if name in FLAGS:                      # a flag that isn't printed reads as False
        return bool(got) == bool(want)
    if name == "line_items":               # scored by count: did the reader find every line?
        return len(got or []) == len(want or [])
    if got is None or want is None:
        return got is None and want is None
    if name in AMOUNTS:
        return abs(float(got) - float(want)) <= AMOUNT_SLACK
    if name == "vendor_name":              # case and punctuation don't matter
        return _letters(got) == _letters(want)
    if name == "bill_to":                  # the same company, however its legal ending is written
        return same_company(got, want)
    if name == "po_number":
        return norm_po(got) == norm_po(want)
    return str(got).strip() == str(want).strip()   # identifiers and dates: exactly as printed


def score_fields(got: dict, golden: dict) -> dict[str, bool]:
    """Right or wrong for each of the 15 scored fields."""
    return {name: _field_right(name, got.get(name), golden.get(name)) for name in FIELD_NAMES}


# ---------------- running one reader ----------------
def _read_first(model_id: str, pdf_bytes: bytes, fresh: bool):
    """Read with the AI before the pipeline does, waiting and retrying on rate limits (free tiers allow only a
    few requests a minute), so the pipeline's read comes from the cache. Returns the read, or None if it failed:
    the pipeline then tries again and falls back to the rules reader, as it would for a visitor."""
    rd = read_pdf(pdf_bytes)
    for wait in (*RATE_LIMIT_WAITS, None):
        try:
            return read_with_ai(model_id, pdf_bytes, rd.images, rd.text, fresh=fresh)
        except AIQuotaError:
            if wait is None:
                return None
            time.sleep(wait)
        except Exception:
            return None
    return None


def _label(reader_id: str | None) -> str:
    if reader_id is None:
        return RULES_LABEL
    spec = catalogue.get_spec(reader_id)
    return spec.label if spec else reader_id


def evaluate(reader_id: str | None, allow_cache: bool = True, on_progress=None, *,
             inject_golden: bool = False, assist: bool = False) -> dict:
    """Score one reader on all 14 samples. Returns {reader, label, summary, results} and saves it to the
    history (except with inject_golden, a test hook that feeds the golden fields straight to the rules).
    assist: also score an AI reader's email drafts and PO suggestions (a few extra AI calls)."""
    spec = catalogue.get_spec(reader_id) if reader_id else None
    expected = expected_results()
    results, runs = [], []
    with workspace.temp_workspace() as db:
        for n, exp in enumerate(expected):
            file = exp["file"]
            if on_progress:
                on_progress(n, len(expected), file)
            pdf_bytes = (INVOICES / file).read_bytes()
            ai_read = _read_first(reader_id, pdf_bytes, fresh=not allow_cache) if reader_id else None
            r = run(pdf_bytes, file, db=db, model_id=reader_id, fresh=False, today=scenario_today(),
                    fields_override=golden_fields(file) if inject_golden else None)
            results.append(_invoice_result(exp, r, ai_read, spec))
            runs.append(r)
    summary = summarize(results)
    summary.update(_helper_checks(reader_id, runs) if assist and reader_id else HELPERS_NOT_RUN)
    summary["label"] = _label(reader_id)
    summary["cached_reads_allowed"] = allow_cache
    reader_key = reader_id or "none"
    not_saved = _why_not_saved(summary, results, inject_golden)
    if not not_saved:
        shared.save_eval(reader_key, summary, results)
    return {"reader": reader_key, "label": summary["label"], "summary": summary, "results": results,
            "saved": not not_saved, "not_saved": not_saved}


def _why_not_saved(summary: dict, results: list[dict], inject_golden: bool) -> str | None:
    """Why this evaluation must not become the reader's published score (None if it can)."""
    if inject_golden:
        return "a test run with the known fields"
    n = summary["ai_fallbacks"]
    if n:   # those invoices were read by the rules reader, so the numbers aren't the model's
        first = next(r["notice"] for r in results if r["notice"])   # e.g. a bad key or a wrong model id
        return (f"{n} of {summary['n_total']} invoices fell back to the rules reader (daily limit, quota, key or "
                f"network), so this isn't {summary['label']}'s score. Not saved; try again later. "
                f"First reason: {first}")
    return None


# ---------------- the AI helpers as extra checks ----------------
HELPERS_NOT_RUN = {"drafts_made": None, "drafts_passed": None, "suggestions_made": None, "suggestions_correct": None}


def _helper_checks(model_id: str, runs: list[dict]) -> dict:
    """(A) An email draft for each invoice that needs the vendor: made, and passed the fact check.
    (B) A PO suggestion for each invoice the rules reader can't match to a PO: asked for, and right."""
    drafts = [ai_assist.draft_vendor_email(model_id, ai_assist.email_facts(r)) for r in runs if ai_assist.vendor_reason(r)]
    made, correct = _suggestion_checks(model_id)
    return {"drafts_made": sum(d["ok"] or d["discarded"] for d in drafts), "drafts_passed": sum(d["ok"] for d in drafts),
            "suggestions_made": made, "suggestions_correct": correct}


def _suggestion_checks(model_id: str) -> tuple[int, int]:
    """Process the samples with the rules reader; where it can't match a PO, ask the model for one and compare
    the suggestion (after the rules check it) with the expected PO."""
    made = correct = 0
    with workspace.temp_workspace() as db:
        for exp in expected_results():
            r = run((INVOICES / exp["file"]).read_bytes(), exp["file"], db=db, today=scenario_today())
            if not ai_assist.needs_po(r):
                continue
            vendor = {"vendor_id": r["vendor_id"], "vendor_name": r["vendor_name"]}
            suggestion = ai_assist.suggest_po(model_id, r["fields"], vendor, store.purchase_orders(db))
            made += 1
            correct += bool(suggestion) and suggestion["po_number"] == exp["po_matched"]
    return made, correct


def _helper_cell(s: dict, done_key: str, made_key: str, word: str, rules: bool) -> str:
    if rules:
        return "No AI"
    if s.get(made_key) is None:
        return "Not run"
    return f"{s[done_key]}/{s[made_key]} {word}"


def _invoice_result(exp: dict, r: dict, ai_read, spec) -> dict:
    fields = score_fields(r["fields"], golden_fields(exp["file"]))
    used_ai = ai_read is not None and r.get("ai") is not None
    # Time per invoice: the pipeline's own work plus the AI read as it was first made (a cached read
    # keeps its original latency), so a cached evaluation still reports what a fresh read takes.
    seconds = r["duration_ms"] / 1000 + (ai_read.latency_ms / 1000 if used_ai else 0)
    return {
        "file": exp["file"], "set": exp["set"], "expected": exp["expected_decision"], "actual": r["decision"],
        "correct": r["decision"] == exp["expected_decision"],
        "false_approval": r["decision"] == "APPROVE" and exp["expected_decision"] != "APPROVE",
        "seconds": round(seconds, 3), "fields": fields, "fields_correct": sum(fields.values()),
        "input_tokens": ai_read.usage.input_tokens if used_ai else None,
        "output_tokens": ai_read.usage.output_tokens if used_ai else None,
        "cost_usd": catalogue.cost_usd(ai_read.usage, spec) if used_ai else None,
        "notice": r.get("ai_notice"),
    }


def _mean(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def summarize(results: list[dict]) -> dict:
    core = [r for r in results if r["set"] == "core"]
    unseen = [r for r in results if r["set"] == "unseen"]
    seconds = [r["seconds"] for r in results]
    misses = [r for r in results if not r["correct"]]
    cost = _mean([r["cost_usd"] for r in results])
    tokens_in, tokens_out = _mean([r["input_tokens"] for r in results]), _mean([r["output_tokens"] for r in results])
    return {
        "n_core": len(core), "correct_core": sum(r["correct"] for r in core),
        "n_unseen": len(unseen), "correct_unseen": sum(r["correct"] for r in unseen),
        "n_total": len(results), "correct_total": sum(r["correct"] for r in results),
        "false_approvals": sum(r["false_approval"] for r in results),
        "misses_to_person": sum(r["actual"] in ("REVIEW", "HOLD") for r in misses),
        "field_accuracy": sum(r["fields_correct"] for r in results) / (len(FIELD_NAMES) * len(results)),
        "median_seconds": statistics.median(seconds), "max_seconds": max(seconds),
        "input_tokens_per_invoice": round(tokens_in) if tokens_in is not None else None,
        "output_tokens_per_invoice": round(tokens_out) if tokens_out is not None else None,
        "cost_per_invoice": cost, "cost_per_1000": cost * 1000 if cost is not None else None,
        "ai_fallbacks": sum(bool(r["notice"]) for r in results),
    }


# ---------------- reporting ----------------
def _reader_sentence(ev: dict) -> str:
    s, rules = ev["summary"], ev["reader"] == "none"
    if s.get("ai_fallbacks") and not rules:
        return f"{ev['label']}: {ev.get('not_saved') or 'some reads fell back to the rules reader.'}"
    name = "Rules alone" if rules else ev["label"]
    unseen_missed = s["n_unseen"] - s["correct_unseen"]
    if rules and s["correct_core"] == s["n_core"] and s["false_approvals"] == 0 and unseen_missed \
            and s["misses_to_person"] == unseen_missed:
        return (f"Rules alone handle all {s['n_core']} familiar invoices but send {unseen_missed} of the "
                f"{s['n_unseen']} unfamiliar ones for review.")
    if s["correct_total"] == s["n_total"]:
        text = f"{name} {'decide' if rules else 'reads'} all {s['n_total']} correctly"
    else:
        text = f"{name} {'get' if rules else 'gets'} {s['correct_total']} of {s['n_total']} right"
    if s.get("cost_per_invoice"):
        text += f" at about {catalogue.format_usd(s['cost_per_invoice'])} per invoice"
    if s["false_approvals"]:
        n = s["false_approvals"]
        text += f", but approved {n} invoice{'s' if n > 1 else ''} it should not have"
    return text + "."


def plain_english(evals: list[dict]) -> str:
    """One sentence per reader, built from the measured numbers."""
    return " ".join(_reader_sentence(ev) for ev in evals)


def table_rows(evals: list[dict]) -> list[dict]:
    """The comparison table: one row per reader."""
    rows = []
    for ev in evals:
        s = ev["summary"]
        rows.append({
            "Reader": ev["label"], "Core": f"{s['correct_core']}/{s['n_core']}",
            "Unseen": f"{s['correct_unseen']}/{s['n_unseen']}", "Total": f"{s['correct_total']}/{s['n_total']}",
            "False approvals": s["false_approvals"], "Field accuracy": f"{s['field_accuracy']:.0%}",
            "Median s": round(s["median_seconds"], 2), "Max s": round(s["max_seconds"], 2),
            "Cost / invoice": catalogue.format_usd(s["cost_per_invoice"]) if s["cost_per_invoice"] else "Free",
            "Cost / 1,000": catalogue.format_usd(s["cost_per_1000"]) if s["cost_per_1000"] else "Free",
            "Email drafts": _helper_cell(s, "drafts_passed", "drafts_made", "passed", ev["reader"] == "none"),
            "PO suggestions": _helper_cell(s, "suggestions_correct", "suggestions_made", "correct", ev["reader"] == "none"),
        })
    return rows


def history(limit: int = 50) -> list[dict]:
    return shared.eval_runs(limit)


def _print_table(rows: list[dict]) -> None:
    headers = list(rows[0])
    widths = [max(len(h), *(len(str(r[h])) for r in rows)) for h in headers]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for r in rows:
        print("  ".join(str(r[h]).ljust(w) for h, w in zip(headers, widths)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score a reader on the 14 labelled sample invoices.")
    parser.add_argument("--reader", default="none", help="'none' for rules + OCR, or a model id from config/models.toml")
    parser.add_argument("--fresh", action="store_true", help="skip cached AI reads (costs fresh AI calls)")
    parser.add_argument("--assist", action="store_true",
                        help="also score the AI email drafts and PO suggestions (a few extra AI calls)")
    args = parser.parse_args(argv)
    reader_id = None if args.reader == "none" else args.reader
    if reader_id and not (catalogue.get_spec(reader_id) and catalogue.is_available(catalogue.get_spec(reader_id))):
        print(f"Model '{reader_id}' is not available: check its id in config/models.toml and that its key is set.")
        return 2
    ev = evaluate(reader_id, allow_cache=not args.fresh, assist=args.assist,
                  on_progress=lambda n, total, file: print(f"  {n + 1:>2}/{total} {file}", file=sys.stderr))
    print()
    _print_table(table_rows([ev]))
    print()
    for r in ev["results"]:
        mark = "ok" if r["correct"] else "XX"
        print(f"{mark} {r['file']:38} expected {r['expected']:8} got {r['actual']:8} "
              f"fields {r['fields_correct']}/{len(FIELD_NAMES)}" + (f"  ({r['notice']})" if r["notice"] else ""))
    print()
    print(plain_english([ev]))
    if ev["not_saved"] and ev["summary"]["ai_fallbacks"]:
        return 3                                     # not a measurement of the model
    return 1 if ev["summary"]["false_approvals"] else 0


if __name__ == "__main__":
    sys.exit(main())
