"""Cache of AI reads in the shared database, keyed by (file hash, model id).

The same invoice read by the same model is never paid for twice: a cached read is instant and free.
"""
from __future__ import annotations

import json
from datetime import datetime

from .. import shared
from .base import AIReadResult, Usage
from .schema import InvoiceFields


def get(file_hash: str, model_id: str) -> AIReadResult | None:
    with shared.connect() as c:
        row = c.execute("SELECT * FROM ai_cache WHERE file_hash = ? AND model_id = ?", (file_hash, model_id)).fetchone()
    if not row:
        return None
    return AIReadResult(fields=InvoiceFields.model_validate_json(row["fields_json"]),
                        usage=Usage(**json.loads(row["usage_json"])), latency_ms=row["latency_ms"],
                        model_id=model_id, input_mode=row["input_mode"], cached=True, created_at=row["created_at"])


def put(file_hash: str, result: AIReadResult) -> None:
    with shared.connect() as c:
        c.execute("INSERT INTO ai_cache (file_hash, model_id, fields_json, usage_json, latency_ms, input_mode, "
                  "created_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT (file_hash, model_id) DO UPDATE SET "
                  "fields_json = excluded.fields_json, usage_json = excluded.usage_json, "
                  "latency_ms = excluded.latency_ms, input_mode = excluded.input_mode, "
                  "created_at = excluded.created_at",
                  (file_hash, result.model_id, result.fields.model_dump_json(),
                   json.dumps({"input_tokens": result.usage.input_tokens, "output_tokens": result.usage.output_tokens}),
                   result.latency_ms, result.input_mode, datetime.now().isoformat(timespec="seconds")))


def last_usage(model_id: str) -> Usage | None:
    """Tokens of this model's most recent read: the basis of its cost-per-invoice badge."""
    with shared.connect() as c:
        row = c.execute("SELECT usage_json FROM ai_cache WHERE model_id = ? ORDER BY created_at DESC LIMIT 1",
                        (model_id,)).fetchone()
    return Usage(**json.loads(row["usage_json"])) if row else None
