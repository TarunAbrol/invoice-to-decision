"""The contract every AI provider implements, and the read loop they all share.

A provider only has to implement ask(): send one request to its API and return the raw reply text and the
token usage. BaseReader.read() does the rest the same way for every provider: choose what to send, parse
and validate the reply, ask once for a correction if it is invalid, and give up with AIReadError if the
correction is invalid too. The engine then falls back to the rules reader; a run never crashes.

The same loop (ask_json) serves the smaller AI helpers in assist.py, which send text only and their own
JSON schema.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Protocol

from .schema import InvoiceFields, build_prompt, invoice_json_schema

REPAIR_NOTE = "Your output failed validation: {error}. Return corrected JSON only."


class AIReadError(Exception):
    """The AI could not produce valid invoice fields (bad output, network, bad key...)."""


class AIQuotaError(AIReadError):
    """The provider refused for rate limit or quota reasons (HTTP 429)."""


class AILimitError(AIReadError):
    """Our own daily cap on fresh AI reads was reached."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens)


@dataclass
class ModelSpec:
    """One [[model]] block from config/models.toml."""
    id: str
    label: str
    provider: str                    # anthropic | gemini | openai_compatible
    model: str                       # the provider's model id
    family: str = "Other"
    api_key_env: str = ""            # empty: no key needed (local Ollama)
    base_url: str | None = None
    pdf_input: bool = False
    image_input: bool = False
    input_price_per_mtok: float = 0.0
    output_price_per_mtok: float = 0.0
    prices_checked: str = ""
    source: str = ""
    free_tier: bool = False
    notes: str = ""
    enabled: bool = True
    verified: bool = False
    passed_eval: str = ""
    structured_output: str = "json_schema"               # or "json_object" for servers without JSON Schema
    request_params: dict = field(default_factory=dict)   # extra arguments passed to the SDK call as-is


@dataclass
class AIReadResult:
    fields: InvoiceFields
    usage: Usage
    latency_ms: int
    model_id: str                    # catalogue id, e.g. "claude-haiku"
    input_mode: str                  # "pdf" | "images" | "text"
    cached: bool = False
    created_at: str | None = None    # when a cached read was first made


@dataclass
class AIRequest:
    """What one model is sent for one invoice (or, for the AI helpers, one short text task)."""
    prompt: str
    input_mode: str
    pdf_bytes: bytes | None = None
    images: list[bytes] = field(default_factory=list)   # PNG pages
    schema: dict | None = None                           # the reply's JSON schema; None means the invoice schema
    schema_name: str = "invoice_fields"


def reply_schema(request: AIRequest) -> dict:
    """The JSON schema the reply must match: the request's own, or the invoice schema."""
    return request.schema or invoice_json_schema()


class AIReader(Protocol):
    spec: ModelSpec

    def read(self, pdf_bytes: bytes, page_images: list[bytes], text: str) -> AIReadResult: ...


def choose_input_mode(spec: ModelSpec, has_text: bool) -> str:
    """The PDF itself if the model takes it, else page images, else the text layer / OCR text."""
    if spec.pdf_input:
        return "pdf"
    if spec.image_input:
        return "images"
    if has_text:
        return "text"
    raise AIReadError(f"{spec.label} reads text only and this scan has no text (no OCR available)")


def load_json_object(reply: str | dict) -> dict:
    """A reply (JSON text, possibly inside a ``` fence, or an already-parsed dict) -> one dict.
    Raises ValueError (json errors are ValueErrors) when it isn't one JSON object."""
    if isinstance(reply, str):
        text = reply.strip()
        fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
        reply = json.loads(fenced.group(1) if fenced else text)
    if not isinstance(reply, dict):
        raise ValueError("expected one JSON object")
    return reply


def parse_fields(reply: str | dict) -> InvoiceFields:
    """A reply -> validated invoice fields. Raises ValueError (pydantic errors are) when it isn't a valid record."""
    return InvoiceFields.model_validate(load_json_object(reply))


def _short(error: Exception) -> str:
    return " ".join(str(error).split())[:300]


class BaseReader:
    """The shared read loop. Subclasses implement ask()."""

    def __init__(self, spec: ModelSpec):
        self.spec = spec

    def ask(self, request: AIRequest, repair: tuple[str, str] | None = None) -> tuple[str, Usage]:
        """Send the request; on a repair round, also the previous reply and the repair note."""
        raise NotImplementedError

    def ask_json(self, request: AIRequest, parse) -> tuple:
        """Ask and parse the reply with parse(reply), which raises ValueError when the reply is invalid. An
        invalid reply gets one correction request; AIReadError if the correction is invalid too.
        Returns (parsed reply, usage of all requests)."""
        reply, usage = self.ask(request)
        try:
            return parse(reply), usage
        except ValueError as first_error:
            note = REPAIR_NOTE.format(error=_short(first_error))
            second_reply, second_usage = self.ask(request, repair=(reply, note))
            usage = usage + second_usage
            try:
                return parse(second_reply), usage
            except ValueError as e:
                raise AIReadError(f"output failed validation twice ({_short(e)})") from e

    def read(self, pdf_bytes: bytes, page_images: list[bytes], text: str) -> AIReadResult:
        mode = choose_input_mode(self.spec, bool(text.strip()))
        request = AIRequest(prompt=build_prompt("" if mode == "pdf" else text), input_mode=mode,
                            pdf_bytes=pdf_bytes if mode == "pdf" else None,
                            images=page_images if mode == "images" else [])
        started = time.perf_counter()
        fields, usage = self.ask_json(request, parse_fields)
        return AIReadResult(fields=fields, usage=usage, latency_ms=int((time.perf_counter() - started) * 1000),
                            model_id=self.spec.id, input_mode=mode)
