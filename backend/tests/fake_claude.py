"""Claude without a network: the real Anthropic SDK client over a scripted HTTP transport.

Everything above the socket is real, so a test sees the request exactly as it would be sent. The
replies are written for the tests; no model produced them.
"""

import asyncio
import json
from typing import Any

import anthropic
import httpx2
import pytest

MODEL = "claude-opus-5-5"
USAGE = {
    "input_tokens": 6000,
    "output_tokens": 4000,
    "cache_creation_input_tokens": 1500,
    "cache_read_input_tokens": 0,
    "output_tokens_details": {"thinking_tokens": 3300},
}
# (6000 x 4 + 4000 x 20 + 1500 x 5) / 1,000,000 dollars
USAGE_COST = "0.1115"
THINKING = {"type": "thinking", "thinking": "", "signature": "signed-by-the-fake"}


def message(output: object, **fields: Any) -> httpx2.Response:
    """A reply holding `output`, as JSON unless it is already text."""
    text = output if isinstance(output, str) else json.dumps(output)
    body = {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "content": [THINKING, {"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": USAGE,
        **fields,
    }
    return httpx2.Response(200, json=body, headers={"request-id": "req_fake"})


def refusal(category: str | None = "cyber", **details: Any) -> httpx2.Response:
    stop_details = {"type": "refusal", "category": category, "explanation": None, **details}
    usage = {"input_tokens": 7500, "output_tokens": 0}
    return message("", content=[], stop_reason="refusal", stop_details=stop_details, usage=usage)


def failure(status: int, text: str = "made up for this test") -> httpx2.Response:
    body = {"type": "error", "error": {"type": "api_error", "message": text}}
    return httpx2.Response(status, json=body, headers={"retry-after-ms": "1"})


class FakeClaude:
    """Answers with `replies` in turn. While `hold` is cleared, every answer waits."""

    def __init__(self) -> None:
        self.replies: list[httpx2.Response | Exception] = []
        self.requests: list[httpx2.Request] = []
        self.hold = asyncio.Event()
        self.hold.set()
        self.asked = asyncio.Event()

    async def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.asked.set()
        assert self.replies, "the model was called more often than the test expects"
        reply = self.replies.pop(0)
        await self.hold.wait()
        if isinstance(reply, Exception):
            raise reply
        return reply

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]

    def client(self, **options: Any) -> anthropic.AsyncAnthropic:
        http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(self._answer))
        return anthropic.AsyncAnthropic(**options, http_client=http_client)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Use this transport wherever the app constructs its SDK client."""
        monkeypatch.setattr("app.narrative.client.AsyncAnthropic", self.client)
