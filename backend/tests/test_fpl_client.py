"""FplClient over recorded FPL responses: a fake clock, no real sleeping and no network."""

import asyncio
import json
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import silent_server
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from app import cache as cache_module
from app import fpl_client as client_module
from app.cache import TtlCache
from app.fpl_client import (
    FplBadResponse,
    FplClient,
    FplError,
    FplNotFound,
    FplRateLimited,
    FplUnavailable,
)

FIXTURES = Path(__file__).parent / "fixtures" / "fpl"
BASE = "https://fantasy.premierleague.com/api/"
LEAGUE = 1338122
KEY = "fpl:bootstrap-static"
TWELVE_HOURS = 43_200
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
        self.spans: list[tuple[float, float]] = []
        self.active = 0
        self.most_active = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        self.requests.append(request)
        started = self.clock.now
        try:
            await asyncio.sleep(0)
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


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def fpl(clock: FakeClock) -> FakeFpl:
    return FakeFpl(clock)


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    async with Redis.from_url(redis_url) as redis:
        await redis.flushdb()
        yield redis
        await redis.flushdb()


def make_client(fpl: FakeFpl, redis: Redis) -> FplClient:
    return FplClient(
        TtlCache(redis, monotonic=fpl.clock.monotonic),
        transport=httpx.MockTransport(fpl.handle),
        monotonic=fpl.clock.monotonic,
        sleep=fpl.clock.sleep,
        uniform=random.Random(14).uniform,  # noqa: S311  (politeness, not security)
        now=lambda: FETCHED_AT + timedelta(seconds=fpl.clock.now - 1000.0),
    )


@pytest.fixture
async def client(fpl: FakeFpl, redis: Redis) -> AsyncIterator[FplClient]:
    async with make_client(fpl, redis) as client:
        yield client


# --- Every endpoint, over the recorded responses ---


async def test_bootstrap(client: FplClient, fpl: FakeFpl) -> None:
    bootstrap = await client.get_bootstrap()
    assert fpl.paths == ["bootstrap-static/"]
    assert [len(bootstrap.events), len(bootstrap.teams)] == [38, 20]
    assert [len(bootstrap.elements), len(bootstrap.chips)] == [686, 8]

    assert bootstrap.events[0].deadline_time == datetime(2026, 8, 21, 17, 30, tzinfo=UTC)
    assert [event.id for event in bootstrap.events if event.is_current] == [16]
    assert bootstrap.teams[0].short_name == "ARS"
    assert bootstrap.teams[0].strength is None
    assert bootstrap.chips[0].model_dump() == {
        "id": 1,
        "name": "wildcard",
        "number": 1,
        "start_event": 2,
        "stop_event": 19,
    }
    assert bootstrap.elements[0].model_dump() == {
        "id": 1,
        "web_name": "Raya",
        "first_name": "David",
        "second_name": "Raya Martín",
        "team": 1,
        "element_type": 1,
        "removed": False,
        "now_cost": 62,
        "cost_change_event": 0,
        "cost_change_start": 2,
        "form": Decimal("2.2"),
        "selected_by_percent": Decimal("42.7"),
        "ep_next": Decimal("2.2"),
        "points_per_game": Decimal("4.5"),
        "total_points": 72,
        "minutes": 1419,
        "status": "a",
        "chance_of_playing_next_round": 100,
        "news": "",
        "news_added": datetime(2026, 11, 21, 19, 0, 5, 753960, tzinfo=UTC),
        "transfers_in_event": 32732,
        "transfers_out_event": 26063,
    }
    # No fitness news stays null: never turned into 100.
    assert sum(e.chance_of_playing_next_round is None for e in bootstrap.elements) == 250


async def test_fixtures(client: FplClient, fpl: FakeFpl) -> None:
    fixtures = await client.get_fixtures()
    assert fpl.paths == ["fixtures/"]
    assert len(fixtures) == 380
    assert fixtures[0].model_dump() == {
        "id": 1,
        "event": 1,
        "kickoff_time": datetime(2026, 8, 21, 19, 0, tzinfo=UTC),
        "team_h": 1,
        "team_a": 7,
        "team_h_difficulty": 2,
        "team_a_difficulty": 5,
        "started": True,
        "finished": True,
        "team_h_score": 3,
        "team_a_score": 0,
    }
    assert sum(fixture.team_h_score is None for fixture in fixtures) == 220


async def test_an_unscheduled_fixture_is_accepted(client: FplClient, fpl: FakeFpl) -> None:
    body = json.loads(recorded("fixtures.json"))[-1:]
    body[0].update(event=None, kickoff_time=None)
    fpl.queue = [ok(body)]
    (fixture,) = await client.get_fixtures()
    assert (fixture.event, fixture.kickoff_time) == (None, None)


async def test_entry(client: FplClient, fpl: FakeFpl) -> None:
    entry = await client.get_entry(1)
    assert fpl.paths == ["entry/1/"]
    assert entry.model_dump(exclude={"leagues"}) == {
        "id": 1,
        "name": "Team 1",
        "player_first_name": "Manager",
        "player_last_name": "1",
        "started_event": 1,
    }
    leagues = entry.leagues.classic
    assert [league.league_type for league in leagues].count("x") == 16
    assert [league.league_type for league in leagues].count("s") == 8
    assert leagues[0].model_dump() == {
        "id": 14,
        "name": "League 14",
        "league_type": "s",
        "rank_count": 1362271,
    }


async def test_entry_history(client: FplClient, fpl: FakeFpl) -> None:
    history = await client.get_entry_history(1)
    assert fpl.paths == ["entry/1/history/"]
    assert [row.event for row in history.current] == list(range(1, 17))
    assert history.current[0].model_dump() == {
        "event": 1,
        "points": 41,
        "total_points": 41,
        "rank": 6875552,
        "overall_rank": 6875541,
        "bank": 0,
        "value": 1000,
        "event_transfers": 0,
        "event_transfers_cost": 0,
        "points_on_bench": 4,
    }
    assert [(chip.name, chip.event) for chip in history.chips] == [
        ("bboost", 2),
        ("wildcard", 3),
        ("freehit", 5),
        ("3xc", 16),
    ]
    assert history.chips[0].time == datetime(2026, 8, 28, 17, 25, 1, 123184, tzinfo=UTC)


async def test_entry_picks(client: FplClient, fpl: FakeFpl) -> None:
    picks = await client.get_entry_picks(1, 16)
    assert fpl.paths == ["entry/1/event/16/picks/"]
    assert picks.active_chip == "3xc"
    assert [pick.position for pick in picks.picks] == list(range(1, 16))
    assert picks.picks[10].model_dump() == {
        "element": 411,
        "position": 11,
        "multiplier": 3,
        "is_captain": True,
        "is_vice_captain": False,
    }
    assert (picks.entry_history.event, picks.entry_history.bank) == (16, 29)
    assert (picks.entry_history.value, picks.entry_history.overall_rank) == (1022, 716835)


async def test_every_recorded_picks_response_is_valid(client: FplClient, fpl: FakeFpl) -> None:
    paths = [path for path in fpl.recordings if path.endswith("/picks/")]
    assert len(paths) == 81
    for path in paths:
        _, entry, _, gameweek, *_ = path.split("/")
        assert len((await client.get_entry_picks(int(entry), int(gameweek))).picks) == 15


@pytest.mark.parametrize("count", [14, 16])
async def test_picks_that_are_not_fifteen_are_refused(
    client: FplClient, fpl: FakeFpl, count: int
) -> None:
    body = json.loads(recorded("picks_1_gw16.json"))
    body["picks"] = (body["picks"] * 2)[:count]
    fpl.queue = [ok(body)]
    with pytest.raises(FplBadResponse):
        await client.get_entry_picks(1, 16)


async def test_entry_transfers(client: FplClient, fpl: FakeFpl) -> None:
    transfers = await client.get_entry_transfers(1)
    assert fpl.paths == ["entry/1/transfers/"]
    assert len(transfers) == 54
    assert transfers[0].model_dump() == {
        "entry": 1,
        "event": 15,
        "time": datetime(2026, 12, 11, 23, 47, 16, 579088, tzinfo=UTC),
        "element_in": 480,
        "element_in_cost": 80,
        "element_out": 427,
        "element_out_cost": 77,
    }


async def test_no_transfers_is_an_empty_list(client: FplClient, fpl: FakeFpl) -> None:
    fpl.queue = [ok([])]
    assert await client.get_entry_transfers(1) == []


async def test_a_transfer_of_another_entry_is_refused(client: FplClient, fpl: FakeFpl) -> None:
    body = json.loads(recorded("entry_1_transfers.json"))
    body[-1]["entry"] = 2
    fpl.queue = [ok(body)]
    with pytest.raises(FplBadResponse):
        await client.get_entry_transfers(1)
    assert client.upstream_down


async def test_standings_page(client: FplClient, fpl: FakeFpl) -> None:
    page = await client.get_standings_page(LEAGUE)
    assert fpl.paths == [f"leagues-classic/{LEAGUE}/standings/?page_standings=1"]
    assert page.league.model_dump() == {
        "id": LEAGUE,
        "name": f"League {LEAGUE}",
        "league_type": "x",
    }
    assert (page.standings.page, page.standings.has_next) == (1, True)
    assert page.standings.results[0].model_dump() == {
        "entry": 79464,
        "entry_name": "Team 79464",
        "player_name": "Manager 79464",
        "rank": 1,
        "last_rank": 2,
        "total": 1152,
        "event_total": 112,
    }


async def test_iter_standings_stops_when_there_is_no_next_page(
    client: FplClient, fpl: FakeFpl
) -> None:
    pages = [page async for page in client.iter_standings(LEAGUE)]
    assert [len(page.standings.results) for page in pages] == [50, 30]
    assert fpl.paths == [
        f"leagues-classic/{LEAGUE}/standings/?page_standings={number}" for number in (1, 2)
    ]


async def test_iter_standings_refuses_the_wrong_page(client: FplClient, fpl: FakeFpl) -> None:
    first = recorded(f"standings_{LEAGUE}_p1.json")
    fpl.queue = [ok(first), ok(first)]
    pages = client.iter_standings(LEAGUE)
    assert (await anext(pages)).standings.page == 1
    with pytest.raises(FplBadResponse):
        await anext(pages)
    assert client.upstream_down


# --- What is sent ---


async def test_only_a_generic_user_agent_and_never_a_cookie(
    client: FplClient, fpl: FakeFpl
) -> None:
    fpl.queue = [
        httpx.Response(
            200, content=recorded("fixtures.json"), headers={"Set-Cookie": "session=1; Path=/"}
        )
    ]
    await client.get_fixtures()
    await client.get_entry(1)
    for request in fpl.requests:
        assert request.method == "GET"
        assert request.headers["User-Agent"] == "DeltaXI/dev personal-fpl-helper"
        assert "Cookie" not in request.headers
        assert "Authorization" not in request.headers


# --- One request at a time, 150-250 ms apart ---


async def test_requests_are_150_to_250_ms_apart(client: FplClient, fpl: FakeFpl) -> None:
    for _ in range(20):
        await client.get_entry(1)
    assert len(fpl.gaps) == 19
    assert all(0.150 - 1e-9 <= gap <= 0.250 + 1e-9 for gap in fpl.gaps)
    assert len({round(gap, 6) for gap in fpl.gaps}) > 10  # drawn again for each request
    assert len(fpl.clock.sleeps) == 19  # nothing to wait for before the first request


async def test_time_already_passed_counts_toward_the_gap(client: FplClient, fpl: FakeFpl) -> None:
    await client.get_entry(1)
    fpl.clock.now += 5
    await client.get_entry(1)
    assert fpl.clock.sleeps == []


async def test_concurrent_callers_are_serialised(client: FplClient, fpl: FakeFpl) -> None:
    # The first request also fails once: its backoff must keep the others waiting.
    fpl.queue = [httpx.Response(503)]
    await asyncio.gather(client.get_entry(1), client.get_fixtures(), client.get_entry_history(1))
    assert fpl.most_active == 1
    assert fpl.paths == ["entry/1/", "entry/1/", "fixtures/", "entry/1/history/"]
    assert fpl.gaps[0] == pytest.approx(1)
    assert all(0.150 - 1e-9 <= gap <= 0.250 + 1e-9 for gap in fpl.gaps[1:])


@pytest.mark.parametrize("moment", ["request", "backoff"])
async def test_a_cancelled_caller_leaves_the_client_usable(
    client: FplClient, fpl: FakeFpl, moment: str
) -> None:
    fpl.queue = [httpx.Response(503)]
    reached = fpl.requests if moment == "request" else fpl.clock.sleeps
    caller = asyncio.create_task(client.get_entry(1))
    for _ in range(1000):
        if reached:
            break
        await asyncio.sleep(0)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert (fpl.active, len(fpl.requests)) == (0, 1)

    fpl.queue = []
    async with asyncio.timeout(1):  # a lock still held would wait for ever
        await client.get_entry(1)
    assert fpl.gaps[0] >= 0.150 - 1e-9


# --- The bootstrap cache ---


async def test_bootstrap_is_cached_in_redis_for_12_hours(
    client: FplClient, fpl: FakeFpl, redis: Redis
) -> None:
    first = await client.get_bootstrap()
    assert TWELVE_HOURS - 60 < await redis.ttl(KEY) <= TWELVE_HOURS

    fpl.clock.now += 3600
    assert await client.get_bootstrap() == first
    assert first.fetched_at == FETCHED_AT + timedelta(seconds=RESPONSE_SECONDS)
    assert client.requests_sent == 1

    # The cache outlives the process: a second client reads the same copy.
    async with make_client(fpl, redis) as other:
        assert await other.get_bootstrap() == first
        assert other.requests_sent == 0


async def test_cached_value_is_the_raw_body_and_when_it_was_fetched(
    client: FplClient, redis: Redis
) -> None:
    bootstrap = await client.get_bootstrap()
    stored = json.loads(await redis.get(KEY) or b"")
    assert stored.keys() == {"fetched_at", "body"}
    assert stored["body"] == json.loads(recorded("bootstrap-static.json"))
    assert datetime.fromisoformat(stored["fetched_at"]) == bootstrap.fetched_at


async def test_expired_bootstrap_is_fetched_again(
    client: FplClient, fpl: FakeFpl, redis: Redis
) -> None:
    await client.get_bootstrap()
    fpl.clock.now += TWELVE_HOURS
    await redis.pexpire(KEY, 0)
    await client.get_bootstrap()
    assert fpl.paths == ["bootstrap-static/"] * 2


async def test_force_skips_the_read_and_overwrites_the_copy(
    client: FplClient, fpl: FakeFpl
) -> None:
    first = await client.get_bootstrap()
    forced = await client.get_bootstrap(force=True)
    assert client.requests_sent == 2
    assert forced.fetched_at > first.fetched_at
    assert await client.get_bootstrap() == forced
    assert client.requests_sent == 2


async def test_an_unreadable_cached_copy_is_fetched_again(client: FplClient, redis: Redis) -> None:
    await redis.set(KEY, b'{"fetched_at": "2026-12-22T09:43:54Z", "body": {}}')
    assert len((await client.get_bootstrap()).events) == 38
    assert client.requests_sent == 1


async def test_a_failed_bootstrap_is_not_cached(
    client: FplClient, fpl: FakeFpl, redis: Redis
) -> None:
    fpl.queue = [ok({"events": []})]
    with pytest.raises(FplBadResponse):
        await client.get_bootstrap()
    assert await redis.exists(KEY) == 0


async def test_without_redis_the_copy_in_memory_lasts_12_hours(
    fpl: FakeFpl, closed_port: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="app.cache")
    async with (
        Redis(host="127.0.0.1", port=closed_port, retry=Retry(NoBackoff(), 0)) as unreachable,
        make_client(fpl, unreachable) as client,
    ):
        first = await client.get_bootstrap()
        fpl.clock.now += TWELVE_HOURS - 1
        assert await client.get_bootstrap() == first
        assert client.requests_sent == 1
        fpl.clock.now += 1
        await client.get_bootstrap()
        assert client.requests_sent == 2
    assert len(caplog.records) == 1  # once per outage


async def test_redis_that_never_answers_counts_as_down(
    fpl: FakeFpl, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache_module, "REDIS_TIMEOUT_SECONDS", 0.02)
    async with (
        silent_server() as port,
        Redis(host="127.0.0.1", port=port) as silent,
        make_client(fpl, silent) as client,
    ):
        first = await client.get_bootstrap()
        assert await client.get_bootstrap() == first
        assert client.requests_sent == 1


class SwitchableRedis(Redis):
    """Real Redis with a connection a test can cut."""

    cut = False

    async def execute_command(self, *args: Any, **options: Any) -> Any:
        if self.cut:
            raise ConnectionRefusedError("cut by the test")
        return await super().execute_command(*args, **options)


@pytest.fixture
async def switchable(redis: Redis, redis_url: str) -> AsyncIterator[SwitchableRedis]:
    switchable = SwitchableRedis.from_url(redis_url)
    assert isinstance(switchable, SwitchableRedis)
    yield switchable
    await switchable.aclose()


async def test_the_copy_in_memory_is_warm_when_redis_drops(
    fpl: FakeFpl, switchable: SwitchableRedis, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="app.cache")
    async with make_client(fpl, switchable) as client:
        first = await client.get_bootstrap()
        for outage in (1, 2):
            switchable.cut = True
            assert await client.get_bootstrap() == first
            assert await client.get_bootstrap() == first
            assert len(caplog.records) == outage
            switchable.cut = False
            assert await client.get_bootstrap() == first
        assert client.requests_sent == 1


async def test_a_refresh_during_an_outage_outlives_the_older_copy_in_redis(
    fpl: FakeFpl, switchable: SwitchableRedis
) -> None:
    async with make_client(fpl, switchable) as client:
        await client.get_bootstrap()
        switchable.cut = True
        forced = await client.get_bootstrap(force=True)
        switchable.cut = False
        assert await client.get_bootstrap() == forced
        assert client.requests_sent == 2


# --- Retries and typed errors ---


def rate_limited(retry_after: str | None = None) -> httpx.Response:
    return httpx.Response(429, headers={} if retry_after is None else {"Retry-After": retry_after})


async def test_429_backs_off_2_4_8_16_seconds(client: FplClient, fpl: FakeFpl) -> None:
    fpl.queue = [rate_limited() for _ in range(4)]
    assert (await client.get_entry(1)).id == 1
    assert fpl.gaps == pytest.approx([2, 4, 8, 16])
    assert client.requests_sent == 5
    assert not client.upstream_down


async def test_429_that_persists_is_a_typed_error(client: FplClient, fpl: FakeFpl) -> None:
    fpl.queue = [rate_limited() for _ in range(5)]
    with pytest.raises(FplRateLimited) as caught:
        await client.get_entry(1)
    assert caught.value.retry_after is None
    assert caught.value.url == f"{BASE}entry/1/"
    assert client.requests_sent == 5
    assert client.upstream_down


async def test_retry_after_is_obeyed(client: FplClient, fpl: FakeFpl) -> None:
    fpl.queue = [rate_limited("7"), rate_limited("60"), rate_limited()]
    await client.get_entry(1)
    assert fpl.gaps == pytest.approx([7, 60, 8])


async def test_retry_after_zero_still_keeps_the_gap(client: FplClient, fpl: FakeFpl) -> None:
    fpl.queue = [rate_limited("0")]
    await client.get_entry(1)
    assert 0.150 - 1e-9 <= fpl.gaps[0] <= 0.250 + 1e-9


@pytest.mark.parametrize("value", ["soon", "-5", "Tue, 22 Dec 2026 10:00:00 GMT"])
async def test_retry_after_without_seconds_is_ignored(
    client: FplClient, fpl: FakeFpl, value: str
) -> None:
    fpl.queue = [rate_limited(value)]
    await client.get_entry(1)
    assert fpl.gaps == pytest.approx([2])


async def test_retry_after_over_60_seconds_is_not_slept(client: FplClient, fpl: FakeFpl) -> None:
    fpl.queue = [rate_limited("61")]
    with pytest.raises(FplRateLimited) as caught:
        await client.get_entry(1)
    assert caught.value.retry_after == 61
    assert fpl.clock.sleeps == []
    assert client.requests_sent == 1


async def test_retry_after_sleeps_at_most_120_seconds_in_total(
    client: FplClient, fpl: FakeFpl
) -> None:
    fpl.queue = [rate_limited("60"), rate_limited("60"), rate_limited("1")]
    with pytest.raises(FplRateLimited) as caught:
        await client.get_entry(1)
    assert caught.value.retry_after == 1
    assert sum(fpl.clock.sleeps) == pytest.approx(120)
    assert client.requests_sent == 3


FAILURES: list[Callable[[], Answer]] = [
    lambda: httpx.Response(500),
    lambda: httpx.Response(503),
    lambda: httpx.ReadTimeout("slow"),
    lambda: httpx.ConnectError("refused"),
    lambda: httpx.RemoteProtocolError("dropped"),
]


@pytest.mark.parametrize("failure", FAILURES)
async def test_an_outage_is_retried_after_1_2_4_seconds(
    client: FplClient, fpl: FakeFpl, failure: Callable[[], Answer]
) -> None:
    fpl.queue = [failure() for _ in range(3)]
    assert (await client.get_entry(1)).id == 1
    assert fpl.gaps == pytest.approx([1, 2, 4])
    assert client.requests_sent == 4
    assert not client.upstream_down


@pytest.mark.parametrize("failure", FAILURES)
async def test_an_outage_that_persists_is_a_typed_error(
    client: FplClient, fpl: FakeFpl, failure: Callable[[], Answer]
) -> None:
    fpl.queue = [failure() for _ in range(4)]
    with pytest.raises(FplUnavailable) as caught:
        await client.get_entry(1)
    assert caught.value.url == f"{BASE}entry/1/"
    assert client.requests_sent == 4
    assert client.upstream_down


async def test_an_attempt_that_never_ends_is_cut_off(
    redis: Redis, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client_module.TIMEOUT_SECONDS == 10
    monkeypatch.setattr(client_module, "TIMEOUT_SECONDS", 0.01)

    async def never_answer(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    transport = httpx.MockTransport(never_answer)
    cache = TtlCache(redis)
    async with FplClient(
        cache, transport=transport, monotonic=clock.monotonic, sleep=clock.sleep
    ) as client:
        with pytest.raises(FplUnavailable):
            await client.get_fixtures()
        assert client.requests_sent == 4
        assert clock.sleeps == pytest.approx([1, 2, 4])


async def test_mixed_failures_share_one_count_of_retries(client: FplClient, fpl: FakeFpl) -> None:
    fpl.queue = [rate_limited(), httpx.Response(503), rate_limited(), httpx.Response(503)]
    with pytest.raises(FplUnavailable):
        await client.get_entry(1)
    assert fpl.gaps == pytest.approx([2, 2, 8])


async def test_404_is_not_found_and_its_body_is_never_parsed(
    client: FplClient, fpl: FakeFpl
) -> None:
    fpl.queue = [fpl.recording(httpx.Request("GET", f"{BASE}entry/0/"))]
    fpl.queue.append(httpx.Response(404, content=b"\xff not json"))
    for _ in range(2):
        with pytest.raises(FplNotFound) as caught:
            await client.get_entry(0)
        assert caught.value.url == f"{BASE}entry/0/"
    assert client.requests_sent == 2
    assert not client.upstream_down


@pytest.mark.parametrize("status", [204, 301, 400, 401, 403])
async def test_any_other_status_is_a_bad_response(
    client: FplClient, fpl: FakeFpl, status: int
) -> None:
    fpl.queue = [httpx.Response(status, headers={"Location": f"{BASE}fixtures/"})]
    with pytest.raises(FplBadResponse, match=str(status)):
        await client.get_fixtures()
    assert client.requests_sent == 1
    assert client.upstream_down


def entry_with(**changes: Any) -> bytes:
    return json.dumps({**json.loads(recorded("entry_1.json")), **changes}).encode()


@pytest.mark.parametrize(
    "body",
    [
        b"<html>The game is being updated.</html>",
        b"",
        b"[]",
        entry_with(started_event=None),
        entry_with(started_event="1"),
        entry_with(leagues={}),
    ],
)
async def test_a_body_that_fails_validation_is_a_bad_response(
    client: FplClient, fpl: FakeFpl, body: bytes
) -> None:
    fpl.queue = [ok(body)]
    with pytest.raises(FplBadResponse):
        await client.get_entry(1)
    assert client.requests_sent == 1
    assert client.upstream_down


async def test_a_body_that_cannot_be_decompressed_is_a_bad_response(redis: Redis) -> None:
    class Garbled(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"not gzip"

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=Garbled())
    )
    async with FplClient(TtlCache(redis), transport=transport) as client:
        with pytest.raises(FplBadResponse):
            await client.get_fixtures()
        assert client.requests_sent == 1


@pytest.mark.parametrize("form", ["n/a", "NaN", "2.25"])
async def test_a_decimal_that_does_not_parse_is_refused(
    client: FplClient, fpl: FakeFpl, form: str
) -> None:
    body = json.loads(recorded("bootstrap-static.json"))
    body["elements"][3]["form"] = form
    fpl.queue = [ok(body)]
    with pytest.raises(FplBadResponse, match=r"elements\.3\.form"):
        await client.get_bootstrap()


async def test_an_error_never_repeats_text_from_the_response(
    client: FplClient, fpl: FakeFpl
) -> None:
    fpl.queue = [ok(entry_with(id="A Private Name"))]
    with pytest.raises(FplBadResponse) as caught:
        await client.get_entry(1)
    assert "Private" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_every_error_is_an_fpl_error() -> None:
    for error in (FplBadResponse, FplNotFound, FplRateLimited, FplUnavailable):
        assert issubclass(error, FplError)


# --- upstream_down and requests_sent ---


async def fails(call: Awaitable[object]) -> None:
    with pytest.raises(FplError):
        await call


async def test_upstream_down_follows_the_last_request(client: FplClient, fpl: FakeFpl) -> None:
    assert not client.upstream_down

    fpl.queue = [httpx.Response(503) for _ in range(4)]
    await fails(client.get_entry(1))
    assert client.upstream_down

    await client.get_entry(1)
    assert not client.upstream_down

    fpl.queue = [httpx.Response(403)]
    await fails(client.get_entry(1))
    assert client.upstream_down

    await fails(client.get_entry(0))  # a 404: FPL answered
    assert not client.upstream_down


async def test_a_cache_hit_says_nothing_about_upstream(client: FplClient, fpl: FakeFpl) -> None:
    await client.get_bootstrap()
    fpl.queue = [httpx.Response(403)]
    await fails(client.get_entry(1))
    await client.get_bootstrap()
    assert client.upstream_down
    assert client.requests_sent == 2


async def test_requests_sent_counts_every_attempt(client: FplClient, fpl: FakeFpl) -> None:
    assert client.requests_sent == 0
    fpl.queue = [httpx.Response(502), httpx.ConnectError("refused")]
    await client.get_entry(1)
    assert client.requests_sent == 3
    await fails(client.get_entry(0))
    assert client.requests_sent == 4
