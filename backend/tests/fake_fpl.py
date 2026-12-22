"""FPL replaced by its recorded responses, and a clock that only moves when told to."""

import asyncio
import json
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from redis.asyncio import Redis

from app.cache import TtlCache
from app.fpl_client import FplClient

FIXTURES = Path(__file__).parent / "fixtures" / "fpl"
BASE = "https://fantasy.premierleague.com/api/"
FETCHED_AT = datetime(2026, 12, 22, 9, 43, 54, tzinfo=UTC)
RESPONSE_SECONDS = 0.4

type Answer = httpx.Response | Exception


def recorded(file: str) -> bytes:
    return (FIXTURES / file).read_bytes()


def ok(body: bytes | Any) -> httpx.Response:
    return httpx.Response(200, content=body if isinstance(body, bytes) else json.dumps(body))


class FakeClock:
    """Time that passes only when the client sleeps or FPL takes time to answer."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def utc_now(self) -> datetime:
        return FETCHED_AT + timedelta(seconds=self.now - 1000.0)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)  # let any other task run, as a real sleep would


class FakeFpl:
    """Answers with the recorded file for a path, or with whatever a test has queued."""

    def __init__(self, clock: FakeClock) -> None:
        manifest = json.loads(recorded("manifest.json"))
        self.recordings = {item["path"]: item for item in manifest["files"]}
        self.clock = clock
        self.queue: list[Answer] = []
        self.requests: list[httpx.Request] = []
        self.requested = asyncio.Event()  # set by the first request
        self.before_answer: Callable[[], Awaitable[None]] | None = None  # runs once
        self.spans: list[tuple[float, float]] = []
        self.active = 0
        self.most_active = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        self.requests.append(request)
        self.requested.set()
        started = self.clock.now
        try:
            await asyncio.sleep(0)
            if self.before_answer:
                hook, self.before_answer = self.before_answer, None
                await hook()
            self.clock.now += RESPONSE_SECONDS
            answer = self.queue.pop(0) if self.queue else self.recording(request)
            if isinstance(answer, Exception):
                raise answer
            return answer
        finally:
            self.spans.append((started, self.clock.now))
            self.active -= 1

    def recording(self, request: httpx.Request) -> httpx.Response:
        item = self.recordings[str(request.url).removeprefix(BASE)]
        return httpx.Response(item["status"], content=recorded(item["file"]))

    @property
    def paths(self) -> list[str]:
        return [str(request.url).removeprefix(BASE) for request in self.requests]

    @property
    def gaps(self) -> list[float]:
        """Seconds from the end of each response to the start of the next request."""
        return [
            later[0] - earlier[1]
            for earlier, later in zip(self.spans, self.spans[1:], strict=False)
        ]


def make_client(fpl: FakeFpl, redis: Redis) -> FplClient:
    return FplClient(
        TtlCache(redis, monotonic=fpl.clock.monotonic),
        transport=httpx.MockTransport(fpl.handle),
        monotonic=fpl.clock.monotonic,
        sleep=fpl.clock.sleep,
        uniform=random.Random(14).uniform,  # noqa: S311  (politeness, not security)
        now=fpl.clock.utc_now,
    )
