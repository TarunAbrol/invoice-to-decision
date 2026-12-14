"""Provider registry: catalogue `provider` name -> reader class. SDKs are imported only when a model is used."""
from __future__ import annotations

from ..base import AIReadError, AIReader, ModelSpec


def _anthropic(spec: ModelSpec) -> AIReader:
    from .anthropic_provider import AnthropicReader
    return AnthropicReader(spec)


def _gemini(spec: ModelSpec) -> AIReader:
    from .gemini_provider import GeminiReader
    return GeminiReader(spec)


def _openai_compatible(spec: ModelSpec) -> AIReader:
    from .openai_compatible import OpenAICompatibleReader
    return OpenAICompatibleReader(spec)


PROVIDER_CLASSES = {"anthropic": _anthropic, "gemini": _gemini, "openai_compatible": _openai_compatible}


def make_reader(spec: ModelSpec) -> AIReader:
    try:
        factory = PROVIDER_CLASSES[spec.provider]
    except KeyError:
        raise AIReadError(f"unknown provider '{spec.provider}'") from None
    return factory(spec)
