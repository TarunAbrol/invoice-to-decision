"""Each provider builds the right request and maps errors correctly. SDK clients are stand-ins: no network."""
import base64
from types import SimpleNamespace

import pytest

from engine.ai.base import AIQuotaError, AIReadError, AIRequest
from engine.ai.schema import invoice_json_schema

from conftest import fake_spec

PDF = b"%PDF-1.4 tiny"
PNG = b"\x89PNG fake"


class StubAnthropicMessages:
    """Stands in for client.messages: records the call and replies with fixed JSON (or raises)."""

    def __init__(self, reply='{"invoice_number": "X-1"}', error=None):
        self.reply, self.error, self.calls = reply, error, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.reply)],
                               usage=SimpleNamespace(input_tokens=1200, output_tokens=150))


def anthropic_reader(**stub_kwargs):
    from engine.ai.providers.anthropic_provider import AnthropicReader

    messages = StubAnthropicMessages(**stub_kwargs)
    reader = AnthropicReader(fake_spec(provider="anthropic", model="claude-haiku-5-5"),
                             client=SimpleNamespace(messages=messages))
    return reader, messages


def test_anthropic_sends_pdf_before_instructions_and_asks_for_the_schema():
    reader, messages = anthropic_reader()
    text, usage = reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    call = messages.calls[0]
    content = call["messages"][0]["content"]
    assert content[0] == {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                         "data": base64.b64encode(PDF).decode()}}
    assert content[1] == {"type": "text", "text": "Read this."}
    assert call["model"] == "claude-haiku-5-5"
    assert call["output_config"] == {"format": {"type": "json_schema", "schema": invoice_json_schema()}}
    assert text == '{"invoice_number": "X-1"}'
    assert (usage.input_tokens, usage.output_tokens) == (1200, 150)


def test_anthropic_sends_page_images_for_image_mode():
    reader, messages = anthropic_reader()
    reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG, PNG]))
    content = messages.calls[0]["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "image", "text"]
    assert content[0]["source"]["media_type"] == "image/png"


def test_anthropic_repair_round_replays_the_bad_reply_then_the_note():
    reader, messages = anthropic_reader()
    reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF), repair=("{bad", "Fix it."))
    roles = [m["role"] for m in messages.calls[0]["messages"]]
    assert roles == ["user", "assistant", "user"]
    assert messages.calls[0]["messages"][1]["content"] == "{bad"
    assert messages.calls[0]["messages"][2]["content"] == "Fix it."


def test_anthropic_rate_limit_becomes_quota_error():
    import anthropic
    import httpx2

    response = httpx2.Response(429, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    reader, _ = anthropic_reader(error=anthropic.RateLimitError("rate limited", response=response, body=None))
    with pytest.raises(AIQuotaError):
        reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))


def test_anthropic_other_api_errors_become_read_errors():
    import anthropic
    import httpx2

    response = httpx2.Response(401, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    reader, _ = anthropic_reader(error=anthropic.AuthenticationError("bad key", response=response, body=None))
    with pytest.raises(AIReadError) as caught:
        reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    assert not isinstance(caught.value, AIQuotaError)
