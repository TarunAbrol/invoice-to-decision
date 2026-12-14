"""The model catalogue: config/models.toml, and which models visitors can use.

available = enabled, has a model id, and its API key is set (or needs none).
listed    = available and passed the accuracy evaluation (passed_eval date), and not hidden today
            after repeated quota errors. Only listed models appear in the visitor's picker.
Adding a model is one [[model]] block in the file; no code changes.
"""
from __future__ import annotations

import dataclasses
import logging
import math
import tomllib
from pathlib import Path

from ..config import ROOT
from ..settings import get_flag, get_setting
from . import limits
from .base import ModelSpec, Usage

CATALOGUE_PATH = ROOT / "config" / "models.toml"
KNOWN_PROVIDERS = {"anthropic", "gemini", "openai_compatible"}
FAMILY_ORDER = ["Claude", "OpenAI", "Gemini", "DeepSeek", "Free models", "Local"]
REQUIRED_KEYS = ("id", "label", "provider", "model")

log = logging.getLogger(__name__)


def _problem(block: dict) -> str | None:
    """Why a [[model]] block can't be used, or None if it's fine."""
    missing = [k for k in REQUIRED_KEYS if k not in block]
    if missing:
        return f"missing {', '.join(missing)}"
    if block["provider"] not in KNOWN_PROVIDERS:
        return f"unknown provider '{block['provider']}'"
    return None


def load_catalogue(path: Path | None = None) -> list[ModelSpec]:
    """Every usable [[model]] block. A broken block is skipped (and logged) so one typo can't take the app down."""
    with open(path or CATALOGUE_PATH, "rb") as f:
        blocks = tomllib.load(f).get("model", [])
    known = {f.name for f in dataclasses.fields(ModelSpec)}
    specs = []
    for block in blocks:
        problem = _problem(block)
        if problem:
            log.warning("Skipping model '%s' in models.toml: %s", block.get("id", "?"), problem)
            continue
        specs.append(ModelSpec(**{k: v for k, v in block.items() if k in known}))
    return specs


def get_spec(model_id: str) -> ModelSpec | None:
    return next((m for m in load_catalogue() if m.id == model_id), None)


def is_available(spec: ModelSpec) -> bool:
    """Enabled, has a model id, and its key is set (local models need none)."""
    has_key = not spec.api_key_env or bool(get_setting(spec.api_key_env))
    return spec.enabled and bool(spec.model) and has_key


def available_models() -> list[ModelSpec]:
    return [m for m in load_catalogue() if is_available(m)]


def listed_models() -> list[ModelSpec]:
    """What visitors can pick: available, evaluated, and not hidden today for quota errors."""
    return [m for m in available_models() if m.passed_eval and not limits.hidden_today(m.id)]


def experimental_models() -> list[ModelSpec]:
    """Available but not yet evaluated. Shown only when SHOW_UNTESTED=true."""
    if not get_flag("SHOW_UNTESTED"):
        return []
    return [m for m in available_models() if not m.passed_eval and not limits.hidden_today(m.id)]


def default_model_id() -> str | None:
    """The 'Recommended' model: AI_DEFAULT_MODEL if listed, else Claude Haiku if listed, else none."""
    listed = [m.id for m in listed_models()]
    wanted = get_setting("AI_DEFAULT_MODEL")
    if wanted in listed:
        return wanted
    return "claude-haiku" if "claude-haiku" in listed else None


def cost_usd(usage: Usage, spec: ModelSpec) -> float:
    return usage.input_tokens * spec.input_price_per_mtok / 1e6 + usage.output_tokens * spec.output_price_per_mtok / 1e6


def format_usd(amount: float) -> str:
    """Two significant figures and never scientific notation: $0.0008, $0.012, $1.50."""
    if amount <= 0:
        return "$0"
    if amount >= 1:
        return f"${amount:,.2f}"
    decimals = 1 - math.floor(math.log10(amount))
    return f"${amount:.{decimals}f}".rstrip("0").rstrip(".")


def cost_badge(spec: ModelSpec, usage: Usage | None) -> str:
    """Cost per invoice for the picker. Never shows '$0' for a price nobody has checked."""
    if not spec.verified or not spec.prices_checked:
        return "price not set"
    if spec.free_tier and spec.input_price_per_mtok == 0 and spec.output_price_per_mtok == 0:
        return "Free, limited"
    if usage is None:
        return "cost not measured yet"
    return f"~{format_usd(cost_usd(usage, spec))}/invoice"
