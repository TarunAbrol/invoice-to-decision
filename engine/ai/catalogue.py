"""The model catalogue: config/models.toml, and which models visitors can use.

available = enabled, has a model id, and its API key is set (or needs none).
listed    = available and passed the accuracy evaluation (passed_eval date), and not hidden today
            after repeated quota errors. Only listed models appear in the visitor's picker.
Adding a model is one [[model]] block in the file; no code changes.
"""
from __future__ import annotations

import dataclasses
import datetime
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


def _expected_type(f: dataclasses.Field) -> type:
    """The Python type a ModelSpec field takes, read from its default (fields without one are text)."""
    if f.default_factory is not dataclasses.MISSING:
        return type(f.default_factory())
    if f.default is dataclasses.MISSING or f.default is None:
        return str
    return type(f.default)


FIELD_TYPES = {f.name: _expected_type(f) for f in dataclasses.fields(ModelSpec)}
TYPE_WORDS = {str: "text in quotes", bool: "true or false (no quotes)", float: "a number (no quotes)", dict: "a table"}


def _clean(key: str, value):
    """The value in the type its field takes, or raise ValueError saying what was expected."""
    want = FIELD_TYPES[key]
    if want is str and isinstance(value, datetime.date):
        return value.isoformat()                      # an unquoted TOML date, e.g. passed_eval = 2026-12-20
    if want is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)                           # a whole-number price, e.g. 2
    if not isinstance(value, want) or (want is not bool and isinstance(value, bool)):
        raise ValueError(f"'{key}' should be {TYPE_WORDS[want]}, not {value!r}")
    return value


def _spec(block: dict) -> ModelSpec:
    """A ModelSpec from one [[model]] block. Raises ValueError saying why the block can't be used."""
    missing = [k for k in REQUIRED_KEYS if k not in block]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    if block["provider"] not in KNOWN_PROVIDERS:
        raise ValueError(f"unknown provider '{block['provider']}'")
    unknown = sorted(set(block) - set(FIELD_TYPES))
    if unknown:
        log.warning("Model '%s' in models.toml: ignoring unknown setting(s) %s", block["id"], ", ".join(unknown))
    # base_url may be left out (None); every other value must have its field's type, so "false" can't enable a model
    return ModelSpec(**{k: _clean(k, v) for k, v in block.items() if k in FIELD_TYPES})


def load_catalogue(path: Path | None = None) -> list[ModelSpec]:
    """Every usable [[model]] block. A broken block is skipped (and logged) so one typo can't take the app
    down; a file that isn't valid TOML lists no models, and the app runs with the rules reader."""
    try:
        with open(path or CATALOGUE_PATH, "rb") as f:
            blocks = tomllib.load(f).get("model", [])
    except (OSError, tomllib.TOMLDecodeError) as e:
        log.error("Can't read models.toml, so no AI models are listed: %s", e)
        return []
    specs = []
    for block in blocks:
        try:
            specs.append(_spec(block))
        except ValueError as e:
            log.warning("Skipping model '%s' in models.toml: %s", block.get("id", "?"), e)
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
