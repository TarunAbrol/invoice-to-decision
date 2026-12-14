"""Claude (Anthropic Messages API).

The PDF goes in as a `document` block (page images as `image` blocks) before the instructions, and the
reply is constrained to our JSON schema with structured outputs (`output_config.format`). Structured
outputs work on every current Claude model; forced tool use does not (Sonnet 5.5 rejects it).
"""
from __future__ import annotations

import base64

import anthropic

from ...settings import get_setting
from ..base import AIQuotaError, AIReadError, AIRequest, BaseReader, ModelSpec, Usage, reply_schema

TIMEOUT_S = 45.0
MAX_RETRIES = 1          # one retry on 429 / 5xx; the SDK backs off between attempts
MAX_TOKENS = 16000       # Haiku 5.5 and Sonnet 5.5 think by default, and thinking counts against this limit


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class AnthropicReader(BaseReader):
    def __init__(self, spec: ModelSpec, client=None):
        super().__init__(spec)
        self.client = client or anthropic.Anthropic(api_key=get_setting(spec.api_key_env),
                                                    timeout=TIMEOUT_S, max_retries=MAX_RETRIES)

    def _content(self, request: AIRequest) -> list[dict]:
        """The document first (PDF or page images), then the instructions."""
        blocks = []
        if request.pdf_bytes:
            blocks.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                          "data": _b64(request.pdf_bytes)}})
        for png in request.images:
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(png)}})
        blocks.append({"type": "text", "text": request.prompt})
        return blocks

    def ask(self, request: AIRequest, repair: tuple[str, str] | None = None) -> tuple[str, Usage]:
        messages = [{"role": "user", "content": self._content(request)}]
        if repair:
            bad_reply, note = repair
            messages += [{"role": "assistant", "content": bad_reply or "(empty reply)"},
                         {"role": "user", "content": note}]
        try:
            message = self.client.messages.create(
                model=self.spec.model, max_tokens=MAX_TOKENS, messages=messages,
                output_config={"format": {"type": "json_schema", "schema": reply_schema(request)}},
                **self.spec.request_params)
        except anthropic.RateLimitError as e:
            raise AIQuotaError(f"rate limited ({e.status_code})") from e
        except anthropic.APIError as e:  # bad key, network, overload after the retry, bad request
            raise AIReadError(f"{type(e).__name__}: {getattr(e, 'api_message', None) or e}") from e
        # A reply cut off by the token limit is half a JSON object; a repair round would fail the same way.
        if message.stop_reason == "max_tokens":
            raise AIReadError("the reply hit the token limit before the JSON was finished")
        # A declined request has no invoice fields to read.
        if message.stop_reason == "refusal":
            raise AIReadError("the model declined to read this document")
        text = "".join(block.text for block in message.content if getattr(block, "type", "") == "text")
        return text, Usage(message.usage.input_tokens, message.usage.output_tokens)
