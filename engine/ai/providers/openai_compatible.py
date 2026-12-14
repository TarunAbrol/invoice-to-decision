"""Any server that speaks the OpenAI Chat Completions API: OpenAI, DeepSeek, OpenRouter, Ollama and others.

Page images go in as `image_url` parts with data URLs, before the instructions. The reply is asked for
with `response_format` json_schema (strict). Servers that don't support JSON Schema reject that; the
reader then retries once with json_object and writes the schema into the prompt instead, and remembers
the fallback for the repair round. Models known to lack JSON Schema set `structured_output = "json_object"`
in the catalogue and skip the first attempt.
"""
from __future__ import annotations

import base64
import json

import openai

from ...settings import get_setting
from ..base import AIQuotaError, AIReadError, AIRequest, BaseReader, ModelSpec, Usage, reply_schema

TIMEOUT_S = 45.0
MAX_RETRIES = 1                  # one retry on 429 / 5xx; the SDK backs off between attempts
QUOTA_STATUSES = {402, 429}      # 429 rate limit or free quota used up; 402 the account is out of credit
SCHEMA_REJECTED = (openai.BadRequestError, openai.UnprocessableEntityError)  # 400 / 422: "unsupported response_format"


def _data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def _with_schema(prompt: str, schema: dict) -> str:
    """json_object mode can't carry a schema, so the prompt spells it out (it also names JSON, as DeepSeek needs)."""
    return f"{prompt}\n\nReturn one JSON object that matches this JSON schema:\n{json.dumps(schema)}"


class OpenAICompatibleReader(BaseReader):
    def __init__(self, spec: ModelSpec, client=None):
        super().__init__(spec)
        # Local servers need no key, but the SDK refuses an empty one; Ollama ignores whatever is sent.
        key = get_setting(spec.api_key_env) if spec.api_key_env else None
        self.client = client or openai.OpenAI(base_url=spec.base_url, api_key=key or "not-needed",
                                              timeout=TIMEOUT_S, max_retries=MAX_RETRIES)
        self.use_json_schema = spec.structured_output == "json_schema"

    def _messages(self, request: AIRequest, repair: tuple[str, str] | None) -> list[dict]:
        """Page images first, then the instructions; on a repair round, the bad reply and the note."""
        prompt = request.prompt if self.use_json_schema else _with_schema(request.prompt, reply_schema(request))
        content = [{"type": "image_url", "image_url": {"url": _data_url(png)}} for png in request.images]
        content.append({"type": "text", "text": prompt})
        messages = [{"role": "user", "content": content}]
        if repair:
            bad_reply, note = repair
            messages += [{"role": "assistant", "content": bad_reply or "(empty reply)"},
                         {"role": "user", "content": note}]
        return messages

    def _response_format(self, request: AIRequest) -> dict:
        if self.use_json_schema:
            return {"type": "json_schema",
                    "json_schema": {"name": request.schema_name, "schema": reply_schema(request), "strict": True}}
        return {"type": "json_object"}

    def _create(self, request: AIRequest, repair: tuple[str, str] | None):
        return self.client.chat.completions.create(model=self.spec.model, messages=self._messages(request, repair),
                                                   response_format=self._response_format(request),
                                                   **self.spec.request_params)

    def ask(self, request: AIRequest, repair: tuple[str, str] | None = None) -> tuple[str, Usage]:
        if request.pdf_bytes:  # this provider type sends page images; the catalogue entry needs pdf_input = false
            raise AIReadError(f"{self.spec.label} can't take a PDF here; set pdf_input = false in models.toml")
        try:
            try:
                response = self._create(request, repair)
            except SCHEMA_REJECTED:
                if not self.use_json_schema:
                    raise
                self.use_json_schema = False  # this server doesn't do JSON Schema: ask for plain JSON instead
                response = self._create(request, repair)
        except openai.APIStatusError as e:
            if e.status_code in QUOTA_STATUSES:
                raise AIQuotaError(f"rate limited or out of credit ({e.status_code})") from e
            raise AIReadError(f"{type(e).__name__} {e.status_code}: {e.message}") from e
        except openai.APIError as e:  # network error or timeout after the retry
            raise AIReadError(f"{type(e).__name__}: {e}") from e
        text = response.choices[0].message.content if response.choices else None
        return text or "", _usage(response.usage)


def _usage(usage) -> Usage:
    """Token counts from the reply; some servers send none, which counts as zero."""
    if usage is None:
        return Usage(0, 0)
    return Usage(usage.prompt_tokens or 0, usage.completion_tokens or 0)
