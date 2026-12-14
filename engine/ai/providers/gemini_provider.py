"""Gemini (google-genai SDK).

The PDF goes in as an inline `Part` (page images likewise) before the instructions, and the reply is
constrained with `response_mime_type="application/json"` plus `response_json_schema`, the JSON Schema
form of Gemini's structured output. It takes the same strict schema the other providers use, so the
schema is not repeated in the prompt.
"""
from __future__ import annotations

from google import genai
from google.genai import errors, types

from ...settings import get_setting
from ..base import AIQuotaError, AIReadError, AIRequest, BaseReader, ModelSpec, Usage, reply_schema

TIMEOUT_MS = 45_000      # the SDK takes milliseconds
ATTEMPTS = 2             # the first try plus one retry on 429 / 5xx; the SDK backs off between them


class GeminiReader(BaseReader):
    def __init__(self, spec: ModelSpec, client=None):
        super().__init__(spec)
        self.client = client or genai.Client(
            api_key=get_setting(spec.api_key_env),
            http_options=types.HttpOptions(timeout=TIMEOUT_MS,
                                           retry_options=types.HttpRetryOptions(attempts=ATTEMPTS)))

    def _parts(self, request: AIRequest) -> list[types.Part]:
        """The document first (PDF or page images), then the instructions."""
        parts = []
        if request.pdf_bytes:
            parts.append(types.Part.from_bytes(data=request.pdf_bytes, mime_type="application/pdf"))
        for png in request.images:
            parts.append(types.Part.from_bytes(data=png, mime_type="image/png"))
        parts.append(types.Part.from_text(text=request.prompt))
        return parts

    def ask(self, request: AIRequest, repair: tuple[str, str] | None = None) -> tuple[str, Usage]:
        contents = [types.Content(role="user", parts=self._parts(request))]
        if repair:
            bad_reply, note = repair
            contents += [types.Content(role="model", parts=[types.Part.from_text(text=bad_reply or "(empty reply)")]),
                         types.Content(role="user", parts=[types.Part.from_text(text=note)])]
        config = types.GenerateContentConfig(response_mime_type="application/json",
                                             response_json_schema=reply_schema(request),
                                             **self.spec.request_params)
        try:
            response = self.client.models.generate_content(model=self.spec.model, contents=contents, config=config)
        except errors.APIError as e:
            if e.code == 429:  # RESOURCE_EXHAUSTED: busy, or out of the free tier's daily quota
                raise AIQuotaError(f"rate limited ({e.status or e.code})") from e
            raise AIReadError(f"{type(e).__name__} {e.code}: {e.message or e.status}") from e
        except Exception as e:  # network failures after the SDK's retries are not APIErrors
            raise AIReadError(f"{type(e).__name__}: {e}") from e
        return response.text or "", _usage(response.usage_metadata)


def _usage(meta) -> Usage:
    """Input and output tokens. Thinking tokens are billed at the output price, so they count as output."""
    if meta is None:
        return Usage(0, 0)
    output = (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
    return Usage(meta.prompt_token_count or 0, output)
