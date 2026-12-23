"""The only code that talks to FPL: one request at a time, politely, with typed errors."""

import asyncio
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Annotated, Self

import httpx
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
)

from app.cache import TtlCache

BASE_URL = "https://fantasy.premierleague.com/api/"
USER_AGENT = "DeltaXI/dev personal-fpl-helper"

# Politeness rules, not settings.
TIMEOUT_SECONDS = 10.0
GAP_SECONDS = (0.150, 0.250)
RATE_LIMIT_BACKOFF_SECONDS = (2.0, 4.0, 8.0, 16.0)
OUTAGE_BACKOFF_SECONDS = (1.0, 2.0, 4.0)
MAX_RETRY_AFTER_SECONDS = 60
MAX_TOTAL_RETRY_AFTER_SECONDS = 120
BOOTSTRAP_KEY = "fpl:bootstrap-static"
BOOTSTRAP_TTL_SECONDS = 43_200


# --- Errors ---


class FplError(Exception):
    """Any failure talking to FPL. The message never quotes a response, which may hold names."""

    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{reason}: {url}")
        self.url = url


class FplNotFound(FplError):
    """HTTP 404."""


class FplRateLimited(FplError):
    """HTTP 429 that lasted through the retries, or asked for too long a wait."""

    def __init__(self, url: str, reason: str, retry_after: int | None) -> None:
        super().__init__(url, reason)
        self.retry_after = retry_after


class FplUnavailable(FplError):
    """A 5xx, timeout or connection error that lasted through the retries."""


class FplBadResponse(FplError):
    """An unexpected status, or a body that is not what the endpoint is documented to return."""


# --- Responses: only the fields DeltaXI reads, all of them required ---


class FplModel(BaseModel):
    # Strict: a number that arrives as text, or the reverse, is a change at FPL to look at.
    model_config = ConfigDict(extra="ignore", strict=True)


OneDecimal = Annotated[Decimal, Field(decimal_places=1)]


class Event(FplModel):
    id: int
    name: str
    deadline_time: AwareDatetime
    is_current: bool
    is_next: bool
    is_previous: bool
    finished: bool
    data_checked: bool


class TeamRecord(FplModel):
    id: int
    name: str
    short_name: str
    strength: int | None


class Element(FplModel):
    id: int
    web_name: str
    first_name: str
    second_name: str
    team: int
    element_type: int
    removed: bool
    now_cost: int
    cost_change_event: int
    cost_change_start: int
    form: OneDecimal
    selected_by_percent: OneDecimal
    ep_next: OneDecimal | None
    points_per_game: OneDecimal
    total_points: int
    minutes: int
    status: str
    chance_of_playing_next_round: int | None  # null: no fitness news
    news: str
    news_added: AwareDatetime | None
    transfers_in_event: int
    transfers_out_event: int


class Chip(FplModel):
    id: int
    name: str
    number: int
    start_event: int
    stop_event: int


class BootstrapStatic(FplModel):
    events: list[Event]
    teams: list[TeamRecord]
    elements: list[Element]
    chips: list[Chip]


class FetchedBootstrap(BootstrapStatic):
    """A bootstrap and when FPL sent it, which may be up to 12 h ago."""

    fetched_at: AwareDatetime


class CachedBootstrap(FplModel):
    fetched_at: AwareDatetime
    body: BootstrapStatic


class FixtureRecord(FplModel):
    id: int
    event: int | None  # null: not scheduled yet
    kickoff_time: AwareDatetime | None
    team_h: int
    team_a: int
    team_h_difficulty: int
    team_a_difficulty: int
    started: bool
    finished: bool
    team_h_score: int | None
    team_a_score: int | None


class ClassicLeagueRef(FplModel):
    id: int
    name: str
    league_type: str
    rank_count: int


class EntryLeagues(FplModel):
    classic: list[ClassicLeagueRef]


class EntryResponse(FplModel):
    id: int
    name: str
    player_first_name: str
    player_last_name: str
    started_event: int
    leagues: EntryLeagues


class EntryGameweek(FplModel):
    event: int
    points: int
    total_points: int
    rank: int | None
    overall_rank: int | None
    bank: int
    value: int
    event_transfers: int
    event_transfers_cost: int
    points_on_bench: int


class PlayedChip(FplModel):
    name: str
    event: int
    time: AwareDatetime


class EntryHistoryResponse(FplModel):
    current: list[EntryGameweek]
    chips: list[PlayedChip]


class Pick(FplModel):
    element: int
    position: int
    multiplier: int
    is_captain: bool
    is_vice_captain: bool


class AutomaticSub(FplModel):
    entry: int
    element_in: int
    element_out: int
    event: int


class EntryPicksResponse(FplModel):
    """Once the gameweek has finished, `picks` is the lineup after `automatic_subs`."""

    picks: Annotated[list[Pick], Field(min_length=15, max_length=15)]
    automatic_subs: list[AutomaticSub]
    entry_history: EntryGameweek
    active_chip: str | None


class TransferRecord(FplModel):
    entry: int
    event: int
    time: AwareDatetime
    element_in: int
    element_in_cost: int
    element_out: int
    element_out_cost: int


class StandingsLeague(FplModel):
    id: int
    name: str
    league_type: str


class StandingsResult(FplModel):
    entry: int
    entry_name: str
    player_name: str
    rank: int
    last_rank: int
    total: int
    event_total: int


class Standings(FplModel):
    has_next: bool
    page: int
    results: list[StandingsResult]


class StandingsPage(FplModel):
    league: StandingsLeague
    standings: Standings


_FIXTURES = TypeAdapter(list[FixtureRecord])
_TRANSFERS = TypeAdapter(list[TransferRecord])


# --- The client ---


class FplClient:
    """Everything DeltaXI asks FPL for. Callers may share it: requests are sent one at a time."""

    def __init__(
        self,
        cache: TtlCache,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        uniform: Callable[[float, float], float] = random.uniform,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=BASE_URL,
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            # Without this, httpx would send back any cookie FPL sets.
            cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
        )
        self._cache = cache
        self._monotonic = monotonic
        self._sleep = sleep
        self._uniform = uniform
        self._now = now
        self._lock = asyncio.Lock()
        self._last_finished: float | None = None
        self._requests_sent = 0
        self._upstream_down = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    @property
    def requests_sent(self) -> int:
        """HTTP attempts so far, retries included, cache hits not."""
        return self._requests_sent

    @property
    def upstream_down(self) -> bool:
        """True when the last request failed after its retries. A 404 is not a failure."""
        return self._upstream_down

    async def get_bootstrap(self, *, force: bool = False) -> FetchedBootstrap:
        """The cached copy while it is under 12 h old, unless `force`."""
        if not force and (cached := await self._read_cached_bootstrap()) is not None:
            return cached
        raw, bootstrap = await self._send(
            "bootstrap-static/", lambda body: (body, BootstrapStatic.model_validate_json(body))
        )
        fetched_at = self._now()
        value = b'{"fetched_at":"%b","body":%b}' % (fetched_at.isoformat().encode(), raw)
        await self._cache.set(BOOTSTRAP_KEY, value, ttl_seconds=BOOTSTRAP_TTL_SECONDS)
        return _fetched(bootstrap, fetched_at)

    async def get_fixtures(self) -> list[FixtureRecord]:
        return await self._send("fixtures/", _FIXTURES.validate_json)

    async def get_entry(self, entry_id: int) -> EntryResponse:
        return await self._send(f"entry/{entry_id}/", EntryResponse.model_validate_json)

    async def get_entry_history(self, entry_id: int) -> EntryHistoryResponse:
        path = f"entry/{entry_id}/history/"
        return await self._send(path, EntryHistoryResponse.model_validate_json)

    async def get_entry_picks(self, entry_id: int, gameweek: int) -> EntryPicksResponse:
        path = f"entry/{entry_id}/event/{gameweek}/picks/"

        def parse(body: bytes) -> EntryPicksResponse:
            answer = EntryPicksResponse.model_validate_json(body)
            sent = answer.entry_history.event
            if sent != gameweek:
                reason = f"FPL sent gameweek {sent} instead of {gameweek}"
                raise FplBadResponse(BASE_URL + path, reason)
            return answer

        return await self._send(path, parse)

    async def get_entry_transfers(self, entry_id: int) -> list[TransferRecord]:
        path = f"entry/{entry_id}/transfers/"

        def parse(body: bytes) -> list[TransferRecord]:
            transfers = _TRANSFERS.validate_json(body)
            if any(transfer.entry != entry_id for transfer in transfers):
                raise FplBadResponse(BASE_URL + path, "FPL sent a transfer of another entry")
            return transfers

        return await self._send(path, parse)

    async def get_standings_page(self, league_id: int, page: int = 1) -> StandingsPage:
        path = f"leagues-classic/{league_id}/standings/?page_standings={page}"

        def parse(body: bytes) -> StandingsPage:
            answer = StandingsPage.model_validate_json(body)
            if answer.standings.page != page:
                reason = f"FPL sent page {answer.standings.page} instead of {page}"
                raise FplBadResponse(BASE_URL + path, reason)
            return answer

        return await self._send(path, parse)

    async def iter_standings(self, league_id: int) -> AsyncIterator[StandingsPage]:
        """Every page of a league, in order. One that adds nobody and announces more is refused."""
        seen: set[int] = set()
        number, has_next = 0, True
        while has_next:
            number += 1
            page = await self.get_standings_page(league_id, number)
            entries = {result.entry for result in page.standings.results}
            has_next = page.standings.has_next
            if has_next and entries <= seen:
                path = f"leagues-classic/{league_id}/standings/?page_standings={number}"
                raise FplBadResponse(BASE_URL + path, "FPL sent a page without new entries")
            seen |= entries
            yield page

    async def _read_cached_bootstrap(self) -> FetchedBootstrap | None:
        cached = await self._cache.get(BOOTSTRAP_KEY)
        if cached is None:
            return None
        try:
            copy = CachedBootstrap.model_validate_json(cached)
        except ValidationError:  # written by another version of this code
            return None
        return _fetched(copy.body, copy.fetched_at)

    async def _send[T](self, path: str, parse: Callable[[bytes], T]) -> T:
        """One request with its waits and retries, alone, and what it says about FPL's health."""
        async with self._lock:
            try:
                result = parse(await self._fetch(path))
            except FplNotFound:  # FPL answered
                self._upstream_down = False
                raise
            except FplError:
                self._upstream_down = True
                raise
            except ValidationError as error:
                self._upstream_down = True
                reason = f"unexpected body from FPL ({_describe(error)})"
                # The validation error quotes the body, so it is not kept as the cause.
                raise FplBadResponse(BASE_URL + path, reason) from None
            self._upstream_down = False
            return result

    async def _fetch(self, path: str) -> bytes:
        """The body of a 200, after as many attempts as the kind of failure allows."""
        url = BASE_URL + path
        failure: FplError
        wait, retries, total_retry_after = 0.0, 0, 0
        while True:
            await self._wait(wait)
            retry_after: int | None = None
            backoff: tuple[float, ...] = OUTAGE_BACKOFF_SECONDS
            try:
                response = await self._attempt(path)
            except httpx.DecodingError:
                raise FplBadResponse(url, "FPL sent a body that cannot be decompressed") from None
            except (httpx.TransportError, TimeoutError) as error:
                failure = FplUnavailable(url, f"no answer from FPL ({type(error).__name__})")
            else:
                status = response.status_code
                if status == 200:
                    return response.content
                if status == 404:
                    raise FplNotFound(url, "FPL answered 404")
                if status == 429:
                    retry_after = _retry_after_seconds(response)
                    total_retry_after += retry_after or 0
                    backoff = RATE_LIMIT_BACKOFF_SECONDS
                    failure = FplRateLimited(url, "FPL answered 429", retry_after)
                    if (retry_after or 0) > MAX_RETRY_AFTER_SECONDS or (
                        total_retry_after > MAX_TOTAL_RETRY_AFTER_SECONDS
                    ):
                        raise failure
                elif status >= 500:
                    failure = FplUnavailable(url, f"FPL answered {status}")
                else:
                    raise FplBadResponse(url, f"FPL answered {status}")
            if retries >= len(backoff):
                raise failure
            wait = backoff[retries] if retry_after is None else retry_after
            retries += 1

    async def _wait(self, at_least: float) -> None:
        """Wait out the gap since the last response, or `at_least` seconds if that is longer."""
        if self._last_finished is None:
            return
        gap = max(self._uniform(*GAP_SECONDS), at_least)
        remaining = self._last_finished + gap - self._monotonic()
        if remaining > 0:
            await self._sleep(remaining)

    async def _attempt(self, path: str) -> httpx.Response:
        self._requests_sent += 1
        try:
            # httpx times each phase on its own; this bounds the whole attempt.
            async with asyncio.timeout(TIMEOUT_SECONDS):
                return await self._http.get(path)
        finally:
            self._last_finished = self._monotonic()


def _fetched(body: BootstrapStatic, fetched_at: datetime) -> FetchedBootstrap:
    return FetchedBootstrap(
        events=body.events,
        teams=body.teams,
        elements=body.elements,
        chips=body.chips,
        fetched_at=fetched_at,
    )


def _retry_after_seconds(response: httpx.Response) -> int | None:
    """`Retry-After` when it is a number of seconds. Any other form counts as no header."""
    try:
        seconds = int(response.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _describe(error: ValidationError) -> str:
    """Where the first problem is and what is wrong, without the value itself."""
    first = error.errors(include_url=False, include_context=False, include_input=False)[0]
    where = ".".join(str(part) for part in first["loc"]) or "body"
    return f"{error.error_count()} problem(s), first at {where}: {first['msg']}"
