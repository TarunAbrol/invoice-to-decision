"""A stand-in model for tests and offline demos: never touches the network.

It answers with known fields for files it recognises (by hash), with scripted replies, or with an error,
and it records every request so tests can check what a real model would have been sent. `assist`, if set,
answers the AI helpers' requests (those with their own schema) so an evaluation can test them too.
"""
from __future__ import annotations

import json

from ...reader import file_sha256
from ..base import AIRequest, BaseReader, ModelSpec, Usage

FAKE_USAGE = Usage(input_tokens=1500, output_tokens=300)


class FakeProvider(BaseReader):
    def __init__(self, spec: ModelSpec, by_hash: dict | None = None, replies: list | None = None,
                 error: Exception | None = None, assist=None):
        super().__init__(spec)
        self.by_hash = by_hash or {}
        self.replies = list(replies) if replies is not None else None
        self.error = error
        self.assist = assist
        self.requests: list[AIRequest] = []
        self.repair_notes: list[str | None] = []
        self._file_hash = ""

    def read(self, pdf_bytes, page_images, text):
        self._file_hash = file_sha256(pdf_bytes)
        return super().read(pdf_bytes, page_images, text)

    def ask(self, request, repair=None):
        self.requests.append(request)
        self.repair_notes.append(repair[1] if repair else None)
        if self.error:
            raise self.error
        if request.schema is not None and self.assist:
            return self.assist(request), FAKE_USAGE
        if self.replies is not None:
            return self.replies.pop(0), FAKE_USAGE
        return json.dumps(self.by_hash.get(self._file_hash, {})), FAKE_USAGE
