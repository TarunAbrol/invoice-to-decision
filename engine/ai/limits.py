"""Limits that protect the owner's API keys on a public link.

A daily cap on fresh (uncached) AI reads (AI_DAILY_LIMIT, default 200), and a per-model count of quota
errors: after 3 in a day the model is hidden from the picker until tomorrow.
"""
from __future__ import annotations

from datetime import date

from .. import shared
from ..settings import get_setting

DEFAULT_DAILY_LIMIT = 200
QUOTA_ERRORS_BEFORE_HIDING = 3


def _today() -> str:
    return date.today().isoformat()


def daily_limit() -> int:
    try:
        return int(get_setting("AI_DAILY_LIMIT") or DEFAULT_DAILY_LIMIT)
    except ValueError:
        return DEFAULT_DAILY_LIMIT


def try_consume() -> bool:
    """Count one fresh AI read. False (and nothing counted) when today's limit is already reached."""
    with shared.connect() as c:
        c.execute("INSERT INTO ai_usage (day, fresh_reads) VALUES (?, 0) ON CONFLICT DO NOTHING", (_today(),))
        cur = c.execute("UPDATE ai_usage SET fresh_reads = fresh_reads + 1 WHERE day = ? AND fresh_reads < ?",
                        (_today(), daily_limit()))
        return cur.rowcount == 1


def fresh_reads_today() -> int:
    with shared.connect() as c:
        row = c.execute("SELECT fresh_reads FROM ai_usage WHERE day = ?", (_today(),)).fetchone()
    return row["fresh_reads"] if row else 0


def record_quota_error(model_id: str) -> int:
    """Count a quota error for this model today; returns today's count."""
    with shared.connect() as c:
        c.execute("INSERT INTO ai_failures (day, model_id, quota_errors) VALUES (?, ?, 0) ON CONFLICT DO NOTHING",
                  (_today(), model_id))
        c.execute("UPDATE ai_failures SET quota_errors = quota_errors + 1 WHERE day = ? AND model_id = ?",
                  (_today(), model_id))
        return c.execute("SELECT quota_errors FROM ai_failures WHERE day = ? AND model_id = ?",
                         (_today(), model_id)).fetchone()["quota_errors"]


def hidden_today(model_id: str) -> bool:
    with shared.connect() as c:
        row = c.execute("SELECT quota_errors FROM ai_failures WHERE day = ? AND model_id = ?",
                        (_today(), model_id)).fetchone()
    return bool(row) and row["quota_errors"] >= QUOTA_ERRORS_BEFORE_HIDING
