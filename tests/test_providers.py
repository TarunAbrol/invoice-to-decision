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

    def __init__(self, reply='{"invoice_number": "X-1"}', error=None, stop_reason="end_turn"):
        self.reply, self.error, self.stop_reason, self.calls = reply, error, stop_reason, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.reply)], stop_reason=self.stop_reason,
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


def test_anthropic_leaves_room_for_thinking_in_the_token_limit():
    # Haiku 5.5 and Sonnet 5.5 think by default, and thinking counts against max_tokens.
    reader, messages = anthropic_reader()
    reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    assert messages.calls[0]["max_tokens"] >= 16000


@pytest.mark.parametrize("stop_reason, words", [("max_tokens", "token limit"), ("refusal", "declined")])
def test_anthropic_cut_off_or_declined_replies_become_read_errors(stop_reason, words):
    reader, _ = anthropic_reader(reply='{"invoice_num', stop_reason=stop_reason)
    with pytest.raises(AIReadError, match=words):
        reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))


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


# ---------------------------------------------------------------- Gemini (google-genai)

class StubGeminiModels:
    """Stands in for client.models: records generate_content calls and replies with fixed JSON (or raises)."""

    def __init__(self, reply='{"invoice_number": "X-1"}', error=None, thoughts=None):
        self.reply, self.error, self.thoughts, self.calls = reply, error, thoughts, []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        usage = SimpleNamespace(prompt_token_count=900, candidates_token_count=120, thoughts_token_count=self.thoughts)
        return SimpleNamespace(text=self.reply, usage_metadata=usage)


def gemini_reader(**stub_kwargs):
    from engine.ai.providers.gemini_provider import GeminiReader

    models = StubGeminiModels(**stub_kwargs)
    reader = GeminiReader(fake_spec(provider="gemini", model="gemini-3.5-flash-lite"),
                          client=SimpleNamespace(models=models))
    return reader, models


def test_gemini_sends_pdf_part_before_instructions_and_asks_for_json_with_the_schema():
    reader, models = gemini_reader()
    text, usage = reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    call = models.calls[0]
    assert call["model"] == "gemini-3.5-flash-lite"
    turn = call["contents"][0]
    assert turn.role == "user"
    assert turn.parts[0].inline_data.data == PDF
    assert turn.parts[0].inline_data.mime_type == "application/pdf"
    assert turn.parts[1].text == "Read this."          # the schema is not repeated in the prompt
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_json_schema == invoice_json_schema()
    assert text == '{"invoice_number": "X-1"}'
    assert (usage.input_tokens, usage.output_tokens) == (900, 120)


def test_gemini_counts_thinking_tokens_as_output():
    reader, _ = gemini_reader(thoughts=300)
    _, usage = reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    assert usage.output_tokens == 420                 # thinking is billed at the output price


def test_gemini_sends_page_images_for_image_mode():
    reader, models = gemini_reader()
    reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG, PNG]))
    parts = models.calls[0]["contents"][0].parts
    assert [p.inline_data.mime_type for p in parts[:2]] == ["image/png", "image/png"]
    assert parts[2].text == "Read this."


def test_gemini_repair_round_replays_the_bad_reply_then_the_note():
    reader, models = gemini_reader()
    reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF), repair=("{bad", "Fix it."))
    contents = models.calls[0]["contents"]
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert contents[1].parts[0].text == "{bad"
    assert contents[2].parts[0].text == "Fix it."


def test_gemini_rate_limit_becomes_quota_error():
    from google.genai import errors

    exhausted = errors.ClientError(429, {"error": {"code": 429, "message": "Quota exceeded",
                                                   "status": "RESOURCE_EXHAUSTED"}})
    reader, _ = gemini_reader(error=exhausted)
    with pytest.raises(AIQuotaError):
        reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))


def test_gemini_other_api_errors_become_read_errors():
    from google.genai import errors

    bad_key = errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid",
                                                 "status": "INVALID_ARGUMENT"}})
    reader, _ = gemini_reader(error=bad_key)
    with pytest.raises(AIReadError) as caught:
        reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    assert not isinstance(caught.value, AIQuotaError)


def test_gemini_network_errors_become_read_errors():
    reader, _ = gemini_reader(error=ConnectionError("connection reset"))      # not a google APIError
    with pytest.raises(AIReadError) as caught:
        reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    assert "connection reset" in str(caught.value)


def test_gemini_client_uses_45s_timeout_and_one_retry(monkeypatch):
    from engine.ai.providers import gemini_provider

    made = {}
    monkeypatch.setattr(gemini_provider.genai, "Client", lambda **kwargs: made.update(kwargs) or "client")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    gemini_provider.GeminiReader(fake_spec(provider="gemini", api_key_env="GEMINI_API_KEY"))
    assert made["api_key"] == "test-key"
    assert made["http_options"].timeout == 45_000          # milliseconds
    assert made["http_options"].retry_options.attempts == 2  # the first try plus one retry


# ---------------------------------------------------------------- OpenAI-compatible (openai SDK)

def openai_error(cls, status):
    import httpx2

    response = httpx2.Response(status, request=httpx2.Request("POST", "https://api.example.com/v1/chat/completions"))
    return cls(f"error {status}", response=response, body=None)


class StubCompletions:
    """Stands in for client.chat.completions: replies in order from `outcomes` (an exception is raised)."""

    def __init__(self, outcomes=None, usage=True):
        self.outcomes = list(outcomes or ['{"invoice_number": "X-1"}'])
        self.usage, self.calls = usage, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        usage = SimpleNamespace(prompt_tokens=800, completion_tokens=100) if self.usage else None
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=outcome))], usage=usage)


def openai_reader(spec_overrides=None, **stub_kwargs):
    from engine.ai.providers.openai_compatible import OpenAICompatibleReader

    completions = StubCompletions(**stub_kwargs)
    spec = fake_spec(provider="openai_compatible", model="gpt-6-luna", **(spec_overrides or {}))
    reader = OpenAICompatibleReader(spec, client=SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    return reader, completions


def test_openai_sends_page_images_as_data_urls_and_asks_for_the_strict_schema():
    reader, completions = openai_reader()
    text, usage = reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG, PNG]))
    call = completions.calls[0]
    content = call["messages"][0]["content"]
    assert [part["type"] for part in content] == ["image_url", "image_url", "text"]
    assert content[0]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert content[2]["text"] == "Read this."
    assert call["model"] == "gpt-6-luna"
    assert call["response_format"] == {"type": "json_schema", "json_schema": {
        "name": "invoice_fields", "schema": invoice_json_schema(), "strict": True}}
    assert text == '{"invoice_number": "X-1"}'
    assert (usage.input_tokens, usage.output_tokens) == (800, 100)


def test_openai_falls_back_to_json_object_with_the_schema_in_the_prompt_when_json_schema_is_rejected():
    import openai

    reader, completions = openai_reader(outcomes=[openai_error(openai.BadRequestError, 400), '{"total": 5}'])
    text, _ = reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG]))
    assert len(completions.calls) == 2
    retry = completions.calls[1]
    assert retry["response_format"] == {"type": "json_object"}
    prompt = retry["messages"][0]["content"][-1]["text"]
    assert prompt.startswith("Read this.")
    assert '"invoice_number"' in prompt and "JSON schema" in prompt
    assert text == '{"total": 5}'


def test_openai_remembers_the_fallback_for_the_repair_round():
    import openai

    reader, completions = openai_reader(outcomes=[openai_error(openai.BadRequestError, 400), "{bad", '{"total": 5}'])
    request = AIRequest(prompt="Read this.", input_mode="images", images=[PNG])
    reader.ask(request)
    reader.ask(request, repair=("{bad", "Fix it."))
    assert len(completions.calls) == 3                     # no second json_schema attempt
    assert completions.calls[2]["response_format"] == {"type": "json_object"}


def test_openai_json_object_models_skip_the_json_schema_attempt():
    reader, completions = openai_reader(spec_overrides={"structured_output": "json_object"})
    reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG]))
    assert len(completions.calls) == 1
    assert completions.calls[0]["response_format"] == {"type": "json_object"}
    assert "JSON schema" in completions.calls[0]["messages"][0]["content"][-1]["text"]


def test_openai_repair_round_replays_the_bad_reply_then_the_note():
    reader, completions = openai_reader()
    reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG]), repair=("{bad", "Fix it."))
    messages = completions.calls[0]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[1]["content"] == "{bad"
    assert messages[2]["content"] == "Fix it."


def test_openai_text_mode_sends_only_text_and_passes_request_params():
    params = {"extra_body": {"provider": {"require_parameters": True}}}
    reader, completions = openai_reader(spec_overrides={"request_params": params})
    reader.ask(AIRequest(prompt="Read this text.", input_mode="text"))
    call = completions.calls[0]
    assert call["messages"][0]["content"] == [{"type": "text", "text": "Read this text."}]
    assert call["extra_body"] == {"provider": {"require_parameters": True}}


def test_openai_missing_usage_counts_as_zero():
    reader, _ = openai_reader(usage=False)
    _, usage = reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG]))
    assert (usage.input_tokens, usage.output_tokens) == (0, 0)


@pytest.mark.parametrize("status", [429, 402])
def test_openai_rate_limit_or_no_credit_becomes_quota_error(status):
    import openai

    cls = openai.RateLimitError if status == 429 else openai.APIStatusError
    reader, _ = openai_reader(outcomes=[openai_error(cls, status)])
    with pytest.raises(AIQuotaError):
        reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG]))


def test_openai_other_api_errors_become_read_errors():
    import openai

    reader, completions = openai_reader(outcomes=[openai_error(openai.AuthenticationError, 401)])
    with pytest.raises(AIReadError) as caught:
        reader.ask(AIRequest(prompt="Read this.", input_mode="images", images=[PNG]))
    assert not isinstance(caught.value, AIQuotaError)
    assert len(completions.calls) == 1                     # a bad key is not retried as json_object


def test_openai_refuses_a_pdf_it_cannot_send():
    reader, completions = openai_reader()
    with pytest.raises(AIReadError, match="pdf_input"):
        reader.ask(AIRequest(prompt="Read this.", input_mode="pdf", pdf_bytes=PDF))
    assert completions.calls == []


def test_openai_client_uses_base_url_45s_timeout_and_one_retry(monkeypatch):
    from engine.ai.providers import openai_compatible

    made = {}
    monkeypatch.setattr(openai_compatible.openai, "OpenAI", lambda **kwargs: made.update(kwargs) or "client")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    openai_compatible.OpenAICompatibleReader(fake_spec(provider="openai_compatible", api_key_env="OPENAI_API_KEY",
                                                       base_url="https://api.openai.com/v1"))
    assert made == {"base_url": "https://api.openai.com/v1", "api_key": "test-key", "timeout": 45.0, "max_retries": 1}


def test_openai_local_server_without_a_key_gets_a_placeholder_key(monkeypatch):
    from engine.ai.providers import openai_compatible

    made = {}
    monkeypatch.setattr(openai_compatible.openai, "OpenAI", lambda **kwargs: made.update(kwargs) or "client")
    openai_compatible.OpenAICompatibleReader(fake_spec(provider="openai_compatible", api_key_env="",
                                                       base_url="http://localhost:11434/v1"))
    assert made["api_key"] == "not-needed"                 # the SDK refuses an empty key; Ollama ignores it


# ---------------- AI helper requests: text only, with their own reply schema ----------------
HELPER_SCHEMA = {"type": "object", "properties": {"po_number": {"type": "string"}}, "required": ["po_number"],
                 "additionalProperties": False}
HELPER = AIRequest(prompt="Pick a PO.", input_mode="text", schema=HELPER_SCHEMA, schema_name="po_suggestion")


def test_every_provider_asks_for_the_requests_own_schema():
    anthropic, anthropic_calls = anthropic_reader()
    anthropic.ask(HELPER)
    assert anthropic_calls.calls[0]["output_config"]["format"]["schema"] == HELPER_SCHEMA
    gemini, gemini_calls = gemini_reader()
    gemini.ask(HELPER)
    assert gemini_calls.calls[0]["config"].response_json_schema == HELPER_SCHEMA
    openai, openai_calls = openai_reader()
    openai.ask(HELPER)
    assert openai_calls.calls[0]["response_format"]["json_schema"] == {
        "name": "po_suggestion", "schema": HELPER_SCHEMA, "strict": True}


def test_json_object_models_get_the_requests_own_schema_in_the_prompt():
    reader, completions = openai_reader({"structured_output": "json_object"})
    reader.ask(HELPER)
    prompt = completions.calls[0]["messages"][0]["content"][-1]["text"]
    assert '"po_number"' in prompt and "line_items" not in prompt
