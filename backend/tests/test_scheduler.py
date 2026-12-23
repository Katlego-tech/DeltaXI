"""The scheduler around the deadline of gameweek 15, on a clock that only the tests move.

FPL is the recorded one, taken back to that deadline: gameweek 15 has not finished, and every squad
is the lineup its manager set, worked out from the recorded substitutions.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import pairwise
from typing import Any

import fake_fpl
import httpx
import pytest
from conftest import running
from fake_fpl import BASE, FETCHED_AT, FakeClock, FakeFpl, make_client, ok, recorded
from ingest_rows import stored
from redis.asyncio import Redis
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel import col, delete, func, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app import main
from app.cache import TtlCache
from app.config import Settings
from app.db import create_engine, open_session
from app.fpl_client import BOOTSTRAP_KEY, EntryPicksResponse, FplClient
from app.ingest.entry import refresh_entry
from app.ingest.lineup import deadline_lineup
from app.ingest.reference import FIXTURES_FETCHED_KEY, refresh_reference
from app.ingest.runs import move_run
from app.models import (
    ChipName,
    ChipPlay,
    GameweekPick,
    IngestionRun,
    LeagueEntry,
    ManagerGameweek,
    NarrativeStatus,
    Position,
    Report,
    RunKind,
    RunStatus,
    StrategyResult,
)
from app.report.facts import IncompleteData
from app.scheduler import Scheduler

ME = 1
G = 15
DEADLINE = datetime(2026, 12, 12, 13, 30, tzinfo=UTC)
PUBLISHED = DEADLINE + timedelta(minutes=5, seconds=30)  # when FPL starts to show the squads
MINUTE = timedelta(minutes=1)
RECORDED_LEAGUE = 1338122  # 80 entries
FIRST, SECOND = 5515, 1757  # their recorded sizes are 6 and 8
BOOTSTRAP: dict[str, Any] = json.loads(recorded("bootstrap-static.json"))
SCHEDULE: list[dict[str, Any]] = json.loads(recorded("fixtures.json"))
ENTRY: dict[str, Any] = json.loads(recorded("entry_1.json"))
RESULTS: list[dict[str, Any]] = [
    row
    for page in (1, 2)
    for row in json.loads(recorded(f"standings_{RECORDED_LEAGUE}_p{page}.json"))["standings"][
        "results"
    ]
]
MINE = next(row for row in RESULTS if row["entry"] == ME)
RIVALS = [row for row in RESULTS if row["entry"] != ME]
RIVAL_IDS = [row["entry"] for row in RIVALS]
SUBSTITUTED = [
    entry
    for entry in RIVAL_IDS
    if json.loads(recorded(f"picks_{entry}_gw{G}.json"))["automatic_subs"]
]

REFERENCE = ["bootstrap-static/", "fixtures/"]
POLL = f"entry/{ME}/event/{G}/picks/"
OWN_ENTRY = [f"entry/{ME}/", f"entry/{ME}/history/", POLL, f"entry/{ME}/transfers/"]

type Play = Callable[..., Any]


def picks_path(entry: int) -> str:
    return f"entry/{entry}/event/{G}/picks/"


def standings_path(league: int, page: int = 1) -> str:
    return f"leagues-classic/{league}/standings/?page_standings={page}"


@cache
def deadline_picks(entry: int) -> bytes:
    """What FPL sent before it made the substitutions."""
    positions = {row["id"]: Position(row["element_type"]) for row in BOOTSTRAP["elements"]}
    body = json.loads(recorded(f"picks_{entry}_gw{G}.json"))
    lineup = deadline_lineup(EntryPicksResponse.model_validate(body), positions)
    picks = [pick.model_dump() for pick in lineup]
    return json.dumps({**body, "picks": picks, "automatic_subs": []}).encode()


class World(FakeFpl):
    """FPL by path, so that a test says what is different and not in which order it is asked."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock)
        self.leagues: dict[int, list[dict[str, Any]]] = {
            SECOND: [MINE, *RIVALS[:4]],
            FIRST: [MINE, *RIVALS[2:5]],
        }
        self.answers: dict[str, httpx.Response | BaseException] = {}  # by the start of the path
        self.has_substituted = False
        self.bootstrap: dict[str, Any] = {
            **BOOTSTRAP,
            "events": [
                {**event, "finished": event["id"] < G, "data_checked": event["id"] < G}
                for event in BOOTSTRAP["events"]
            ],
        }

    def recording(self, request: httpx.Request) -> httpx.Response:
        path = str(request.url).removeprefix(BASE)
        for start, answer in self.answers.items():
            if path.startswith(start):
                if isinstance(answer, BaseException):
                    raise answer
                return httpx.Response(answer.status_code, content=answer.content)
        if path == REFERENCE[0]:
            return ok(self.bootstrap)
        if path == f"entry/{ME}/":
            mine = [row for row in ENTRY["leagues"]["classic"] if row["id"] in self.leagues]
            return ok({**ENTRY, "leagues": {"classic": mine}})
        for league, rows in self.leagues.items():
            if path == standings_path(league) and league != RECORDED_LEAGUE:
                sent = {"has_next": False, "page": 1, "results": rows}
                about = {"id": league, "name": "Recorded", "league_type": "x"}
                return ok({"league": about, "standings": sent})
        if path.endswith("/picks/"):
            entry, gameweek = int(path.split("/")[1]), int(path.split("/")[3])
            if gameweek != G or self.clock.utc_now() < PUBLISHED:
                return httpx.Response(404)
            if self.has_substituted and entry != ME:
                return super().recording(request)
            return ok(deadline_picks(entry))
        return super().recording(request)


@pytest.fixture
def clock() -> FakeClock:
    clock = FakeClock()
    move_to(clock, PUBLISHED)
    return clock


@pytest.fixture
def fpl(clock: FakeClock) -> World:
    return World(clock)


def move_to(clock: FakeClock, moment: datetime) -> None:
    clock.now += (moment - clock.utc_now()).total_seconds()


@pytest.fixture
async def app_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url)
    yield engine
    await engine.dispose()


class Stop(BaseException):
    """Ends the loop from inside its sleep."""


@pytest.fixture
def start(
    environment: pytest.MonkeyPatch,
    app_engine: AsyncEngine,
    redis: Redis,
    client: FplClient,
    clock: FakeClock,
) -> Callable[..., Scheduler]:
    """A scheduler as a process that has just started has it."""
    environment.setenv("DELTAXI_ENTRY_ID", str(ME))

    def new(*, ticks: int = 1) -> Scheduler:
        left = ticks

        async def sleep(seconds: float) -> None:
            nonlocal left
            left -= 1
            if left == 0:
                raise Stop
            await clock.sleep(seconds)

        cache = TtlCache(redis, monotonic=clock.monotonic)
        return Scheduler(
            Settings(), app_engine, redis, cache, client, now=clock.utc_now, sleep=sleep
        )

    return new


@pytest.fixture
def scheduler(start: Callable[..., Scheduler]) -> Scheduler:
    return start()


@pytest.fixture
def play(clock: FakeClock, fpl: World) -> Play:
    """Tick once a minute, and return what FPL was asked meanwhile."""

    async def run(scheduler: Scheduler, minutes: int = 1, *, every: float = 60) -> list[str]:
        before = len(fpl.requests)
        for _ in range(minutes):
            await scheduler.tick()
            clock.now += every
        return fpl.paths[before:]

    return run


async def later(clock: FakeClock, redis: Redis, time: timedelta = timedelta(hours=12)) -> None:
    """Redis keeps its own time, so what has expired by the clock is removed by hand."""
    clock.now += time.total_seconds()
    await redis.delete(BOOTSTRAP_KEY, FIXTURES_FETCHED_KEY)


async def runs(db: AsyncSession, kind: RunKind | None = None) -> list[IngestionRun]:
    found = [run for run in await stored(db, IngestionRun) if kind in (None, run.kind)]
    return sorted(found, key=lambda run: run.started_at)


async def outcomes(db: AsyncSession, kind: RunKind) -> list[str]:
    return [run.status for run in await runs(db, kind)]


def unavailable() -> httpx.Response:
    return httpx.Response(503)


def capture(caplog: pytest.LogCaptureFixture) -> None:
    caplog.clear()
    caplog.set_level("INFO", logger="app")


# --- A deadline passes ---


async def test_a_deadline_refreshes_everything_once_and_in_order(
    db: AsyncSession, scheduler: Scheduler, play: Play, clock: FakeClock, fpl: World
) -> None:
    move_to(clock, DEADLINE - 2 * MINUTE)
    before = await play(scheduler, 2)
    # Nothing is stored yet, so the gameweek before is asked for too. FPL has no answer for it.
    assert before[:2] == REFERENCE
    assert set(before[2:]) == {f"entry/{ME}/event/{G - 1}/picks/"}

    move_to(clock, DEADLINE + MINUTE)
    assert await play(scheduler, 3) == [POLL] * 3  # not yet
    assert await runs(db, RunKind.entry) == []

    move_to(clock, PUBLISHED)
    went_live = await play(scheduler)
    rivals = [picks_path(entry) for entry in (*RIVAL_IDS[2:5], *RIVAL_IDS[:2])]
    assert went_live == [
        POLL,
        *REFERENCE,
        *OWN_ENTRY,
        standings_path(FIRST),
        *rivals[:3],
        standings_path(SECOND),
        *rivals[3:],
    ]
    assert [(run.kind, run.target_id, run.gameweek, run.status) for run in await runs(db)] == [
        (RunKind.reference, None, G - 1, RunStatus.complete),
        (RunKind.reference, None, G, RunStatus.complete),
        (RunKind.entry, ME, G, RunStatus.complete),
        (RunKind.league, FIRST, G, RunStatus.complete),
        (RunKind.league, SECOND, G, RunStatus.complete),
    ]

    [report] = await stored(db, Report)
    assert (report.manager_id, report.gameweek, report.squad_as_of_gameweek) == (ME, G + 1, G)
    assert report.summary_status == NarrativeStatus.not_requested
    results = await stored(db, StrategyResult)
    assert {row.strategy_id for row in results} == {
        "template",
        "differentials",
        "fixture_swings",
        "captaincy",
        "chips",
        "minileague",
    }
    assert {row.league_id for row in results if row.strategy_id == "minileague"} == {FIRST, SECOND}
    assert {row.generated_at for row in results} == {report.generated_at}
    assert {row.explanation_status for row in results} == {NarrativeStatus.not_requested}

    assert await play(scheduler, 120) == []  # nothing is refreshed twice
    assert len(await runs(db)) == 5
    [same] = await stored(db, Report)
    assert same.generated_at == report.generated_at


async def test_the_requests_of_one_deadline_are_those_the_design_counts(
    db: AsyncSession,
    scheduler: Scheduler,
    play: Play,
    fpl: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fpl.leagues = {RECORDED_LEAGUE: RESULTS}
    await play(scheduler)
    entry, league = [run for run in await runs(db) if run.kind != RunKind.reference]
    assert (entry.request_count, league.request_count) == (4, 2 + 79)
    assert league.status == RunStatus.complete
    golive = next(i for i, path in enumerate(fpl.paths) if path == POLL)
    # The forced bootstrap and fixtures, and the formula: 4 + the pages + the unique rivals.
    assert len(fpl.paths[golive + 1 :]) == 2 + (4 + 2 + 79)


@pytest.mark.parametrize("flagged", [None, G - 1, G + 1])
async def test_the_deadline_alone_decides_the_gameweek(
    scheduler: Scheduler, play: Play, fpl: World, flagged: int | None
) -> None:
    for event in fpl.bootstrap["events"]:
        event["is_current"] = event["is_next"] = event["id"] == flagged
    assert POLL in await play(scheduler)


async def test_fpl_is_polled_once_a_minute_and_after_two_hours_every_ten(
    scheduler: Scheduler, play: Play, clock: FakeClock, fpl: World
) -> None:
    fpl.answers[POLL] = httpx.Response(404)
    asked: list[float] = []
    started = clock.now
    while clock.now < started + timedelta(minutes=180).total_seconds():
        if POLL in await play(scheduler, every=0):
            asked.append(clock.now)
        clock.now += 15
    gaps = [later - earlier for earlier, later in pairwise(asked)]
    early = [gap for at, gap in zip(asked, gaps, strict=False) if at < started + 7000]
    late = [gap for at, gap in zip(asked, gaps, strict=False) if at > started + 7260]
    assert min(early) >= 60 and max(early) < 80
    assert len(late) >= 4
    assert min(late) >= 600 and max(late) < 620


async def test_an_outage_while_polling_is_retried(
    db: AsyncSession,
    scheduler: Scheduler,
    play: Play,
    fpl: World,
    client: FplClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fpl.answers[POLL] = unavailable()
    capture(caplog)
    await play(scheduler, 2)
    assert client.upstream_down
    assert await runs(db, RunKind.entry) == []
    assert caplog.text.count("503") == 2
    fpl.answers.clear()
    await play(scheduler)
    assert await outcomes(db, RunKind.entry) == ["complete"]


async def test_the_moment_the_squads_appear_is_logged(
    scheduler: Scheduler, play: Play, caplog: pytest.LogCaptureFixture
) -> None:
    capture(caplog)
    await play(scheduler, 2)
    lines = [record.getMessage() for record in caplog.records]
    [golive] = [line for line in lines if line.startswith("golive")]
    assert f"gameweek={G}" in golive and "golive_at=2026-12-12T13:35:3" in golive
    assert not any(line.startswith("budget_exceeded") for line in lines)


async def test_a_slow_refresh_is_finished_and_logged(
    db: AsyncSession,
    scheduler: Scheduler,
    play: Play,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(fake_fpl, "RESPONSE_SECONDS", 8)
    capture(caplog)
    await play(scheduler, 3)
    assert await outcomes(db, RunKind.league) == ["complete", "complete"]
    lines = [record.getMessage() for record in caplog.records]
    [golive] = [line for line in lines if line.startswith("golive")]
    [line] = [line for line in lines if line.startswith("budget_exceeded")]
    said = dict(part.split("=") for part in line.split()[1:])
    finished = max(run.finished_at for run in await runs(db) if run.finished_at)
    assert said["gameweek"] == str(G)
    assert said["golive_at"] == golive.split("golive_at=")[1]
    assert datetime.fromisoformat(said["finished_at"]) == finished
    elapsed = finished - datetime.fromisoformat(said["golive_at"])
    assert float(said["elapsed_s"]) == pytest.approx(elapsed.total_seconds(), abs=0.1)
    assert int(said["request_count"]) == sum(run.request_count for run in await runs(db))


async def test_a_deadline_has_passed_at_its_very_second(
    scheduler: Scheduler, play: Play, clock: FakeClock
) -> None:
    move_to(clock, DEADLINE - MINUTE)
    await play(scheduler)
    clock.now = 1000 + (DEADLINE - FETCHED_AT).total_seconds() - 1
    assert POLL not in await play(scheduler, every=1)
    assert clock.utc_now() == DEADLINE
    assert await play(scheduler) == [POLL]


# --- Between deadlines ---


async def test_between_deadlines_only_changed_facts_make_a_new_report(
    db: AsyncSession, scheduler: Scheduler, play: Play, clock: FakeClock, redis: Redis, fpl: World
) -> None:
    await play(scheduler)
    [first] = await stored(db, Report)

    await later(clock, redis)
    assert await play(scheduler, 5) == REFERENCE
    [same] = await stored(db, Report)
    assert (same.id, same.generated_at) == (first.id, first.generated_at)

    captain = next(p for p in json.loads(deadline_picks(ME))["picks"] if p["is_captain"])
    for element in fpl.bootstrap["elements"]:
        if element["id"] == captain["element"]:
            element["news"] = "Changed by this test"
    await later(clock, redis)
    assert await play(scheduler, 5) == REFERENCE
    reports = sorted(await stored(db, Report), key=lambda report: report.generated_at)
    assert len(reports) == 2
    assert reports[1].facts["players"][str(captain["element"])]["news"] == "Changed by this test"


async def test_after_the_last_deadline_there_is_no_report(
    db: AsyncSession, scheduler: Scheduler, play: Play, clock: FakeClock
) -> None:
    last = datetime.fromisoformat(BOOTSTRAP["events"][-1]["deadline_time"])
    move_to(clock, last + MINUTE)
    await play(scheduler)
    [run] = await runs(db)
    done = {"kind": RunKind.entry, "target_id": ME, "gameweek": 38, "status": RunStatus.complete}
    db.add(IngestionRun(**done, started_at=run.started_at, finished_at=run.finished_at))
    await db.commit()
    await play(scheduler, 2)
    assert await stored(db, Report) == []


async def test_before_the_first_deadline_only_the_reference_data_is_fetched(
    scheduler: Scheduler, play: Play, clock: FakeClock
) -> None:
    move_to(clock, datetime(2026, 7, 1, tzinfo=UTC))
    assert await play(scheduler, 3) == REFERENCE


# --- FPL is down, and stages that fail ---


async def test_while_fpl_is_down_the_last_good_data_is_served(
    db: AsyncSession,
    scheduler: Scheduler,
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
    api: httpx.AsyncClient,
) -> None:
    await play(scheduler)
    good = (await api.get("/api/v1/report")).json()
    assert (good["status"], good["gameweek"]) == ("complete", G + 1)

    await later(clock, redis)
    fpl.answers[""] = unavailable()
    await play(scheduler)
    failed = (await runs(db, RunKind.reference))[-1]
    assert failed.status == RunStatus.failed
    assert failed.error is not None and "503" in failed.error

    health = (await api.get("/api/v1/health")).json()
    assert health["upstream"] == "down"
    assert health["refresh"]["reference"]["last_run_status"] == "failed"
    assert health["refresh"]["reference"]["last_error"] == failed.error
    body = (await api.get("/api/v1/report")).json()
    assert (body["status"], body["stale"]["reason"]) == ("stale", "upstream_down")
    assert body["facts"] == good["facts"]

    fpl.answers.clear()
    await play(scheduler, 6)
    assert (await api.get("/api/v1/health")).json()["upstream"] == "ok"


async def test_a_failed_stage_is_retried_every_five_minutes_and_twelve_times(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, fpl: World
) -> None:
    fpl.answers[f"entry/{ME}/history/"] = unavailable()
    scheduler = start()
    await play(scheduler, 120)
    tried = await runs(db, RunKind.entry)
    assert [run.status for run in tried] == ["failed"] * 13
    for before, after in pairwise(tried):
        assert before.finished_at is not None
        assert timedelta(minutes=5) <= after.started_at - before.finished_at < timedelta(minutes=7)
    assert fpl.paths.count(REFERENCE[0]) == 2  # the reference stage is done, and not repeated

    # The count is in the database, so a restart does not start it again.
    assert await play(start(), 10) == []


def pauses(tried: list[IngestionRun]) -> list[timedelta]:
    """From the end of each run to the start of the next."""
    ended = [run.finished_at for run in tried if run.finished_at]
    return [run.started_at - end for end, run in zip(ended, tried[1:], strict=False)]


@pytest.mark.parametrize("when", ["nothing is stored", "after the last deadline"])
async def test_the_reference_refresh_never_stops_for_good(
    db: AsyncSession,
    scheduler: Scheduler,
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
    when: str,
) -> None:
    """The gameweek cannot advance here, so nothing else would start it again."""
    gameweek = None
    if when == "after the last deadline":
        gameweek = 38
        move_to(clock, datetime.fromisoformat(BOOTSTRAP["events"][-1]["deadline_time"]) + MINUTE)
        await play(scheduler)
        await later(clock, redis)
    stored_before = len(await runs(db))
    fpl.answers[""] = unavailable()

    await play(scheduler, 120)
    failed = (await runs(db))[stored_before:]
    assert [(run.gameweek, run.status) for run in failed] == [(gameweek, "failed")] * 13
    assert all(5 * MINUTE <= pause < 7 * MINUTE for pause in pauses(failed))

    await play(scheduler, 30 * 6, every=600)  # 30 hours
    failed = (await runs(db))[stored_before:]
    assert len(failed) == 13 + 2
    twelve = timedelta(hours=12)
    assert all(twelve <= pause < twelve + 12 * MINUTE for pause in pauses(failed)[12:])

    fpl.answers.clear()
    await play(scheduler, 12 * 6, every=600)
    recovered = (await runs(db, RunKind.reference))[stored_before + 15 :]
    # With nothing stored the deadline is found only now, and has a refresh of its own.
    assert [run.status for run in recovered] == ["complete"] * (1 if gameweek else 2)


async def test_a_new_gameweek_has_its_own_reference_retries(
    db: AsyncSession, scheduler: Scheduler, play: Play, clock: FakeClock, redis: Redis, fpl: World
) -> None:
    move_to(clock, DEADLINE - timedelta(hours=14, minutes=1))
    await play(scheduler)
    await later(clock, redis)
    fpl.answers[""] = unavailable()
    await play(scheduler, 115)
    assert await outcomes(db, RunKind.reference) == ["complete", *["failed"] * 13]
    assert clock.utc_now() < DEADLINE

    move_to(clock, DEADLINE)
    await play(scheduler)
    newest = (await runs(db, RunKind.reference))[-1]
    assert (newest.gameweek, newest.status) == (G, "failed")
    await play(scheduler, 120)
    tried = [run for run in await runs(db, RunKind.reference) if run.gameweek == G]
    assert len(tried) == 13


async def test_a_reference_refresh_that_fails_at_the_deadline_is_forced_again(
    db: AsyncSession, scheduler: Scheduler, play: Play, clock: FakeClock, fpl: World
) -> None:
    move_to(clock, DEADLINE - MINUTE)
    await play(scheduler)
    move_to(clock, PUBLISHED)
    fpl.answers["fixtures/"] = unavailable()
    await play(scheduler)
    assert await outcomes(db, RunKind.reference) == ["complete", "failed"]
    # There is a squad, but nothing yet that describes the next gameweek.
    [entry] = await runs(db, RunKind.entry)
    assert entry.error is not None and IncompleteData.missing_in(entry.error) is not None
    assert await stored(db, Report) == []

    fpl.answers.clear()
    assert await play(scheduler, 7) == REFERENCE
    assert len(await stored(db, Report)) == 1


async def test_a_partial_league_is_retried_once(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World
) -> None:
    missing = RIVAL_IDS[0]  # in the second league only
    fpl.answers[picks_path(missing)] = unavailable()
    await play(scheduler)
    assert await outcomes(db, RunKind.league) == ["complete", "partial"]

    assert await play(scheduler, 4) == []
    again = await play(scheduler, 30)
    assert again == [standings_path(SECOND), *[picks_path(missing)] * 4]
    _, first, second = await runs(db, RunKind.league)
    assert (second.target_id, second.status) == (SECOND, RunStatus.partial)
    assert first.finished_at is not None
    assert second.started_at - first.finished_at >= timedelta(minutes=5)


async def test_a_league_completed_later_reaches_the_strategies(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World
) -> None:
    fpl.answers[standings_path(SECOND)] = unavailable()
    await play(scheduler)
    assert await outcomes(db, RunKind.league) == ["complete", "failed"]
    fpl.answers.clear()
    await play(scheduler, 8)
    assert await outcomes(db, RunKind.league) == ["complete", "failed", "complete"]
    results = await stored(db, StrategyResult)
    last_step = max(row.generated_at for row in results)
    tactics = [row for row in results if row.strategy_id == "minileague"]
    assert {row.league_id for row in tactics if row.generated_at == last_step} == {FIRST, SECOND}


@pytest.mark.parametrize("refusal", ["no_picks", "substituted", "finished"])
async def test_a_league_that_fpl_will_never_answer_for_is_not_retried(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World, refusal: str
) -> None:
    fpl.leagues = {FIRST: [MINE, *RIVALS[:2]]}
    if refusal == "finished":
        for event in fpl.bootstrap["events"]:
            event["finished"] = event["id"] <= G
    for entry in RIVAL_IDS[:2]:
        if refusal == "no_picks":
            fpl.answers[picks_path(entry)] = httpx.Response(404)
        elif refusal == "substituted":
            body = json.loads(deadline_picks(entry))
            starter, substitute = body["picks"][0]["element"], body["picks"][11]["element"]
            swap = {"entry": entry, "element_in": starter, "element_out": substitute, "event": G}
            fpl.answers[picks_path(entry)] = ok({**body, "automatic_subs": [swap]})
    await play(scheduler)
    [run] = await runs(db, RunKind.league)
    assert run.status == RunStatus.failed
    assert run.error is not None and refusal in run.error
    assert await play(scheduler, 30) == []


async def test_a_league_that_failed_for_two_reasons_is_retried(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World
) -> None:
    """The last rival has no picks for good, but the first one may have them later."""
    fpl.leagues = {FIRST: [MINE, *RIVALS[:2]]}
    fpl.answers[picks_path(RIVAL_IDS[0])] = unavailable()
    fpl.answers[picks_path(RIVAL_IDS[1])] = httpx.Response(404)
    await play(scheduler)
    del fpl.answers[picks_path(RIVAL_IDS[0])]
    await play(scheduler, 8)
    assert await outcomes(db, RunKind.league) == ["failed", "partial"]


async def test_a_rival_skipped_after_an_outage_does_not_end_the_retries_of_a_league(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World
) -> None:
    """The one before him has no picks for good, but why he was skipped is another matter."""
    down, refused, good = RIVALS[:3]
    fpl.leagues = {FIRST: [MINE, down, good], SECOND: [MINE, refused, down]}
    fpl.answers[picks_path(down["entry"])] = unavailable()
    fpl.answers[picks_path(refused["entry"])] = httpx.Response(404)
    await play(scheduler)
    second = (await runs(db, RunKind.league))[-1]
    assert second.failed_entry_ids == [refused["entry"], down["entry"]]
    assert await outcomes(db, RunKind.league) == ["partial", "failed"]

    del fpl.answers[picks_path(down["entry"])]
    again = await play(scheduler, 8)
    assert await outcomes(db, RunKind.league) == ["partial", "failed", "complete", "partial"]
    assert picks_path(refused["entry"]) not in again
    assert await play(scheduler, 30) == []


async def test_a_league_is_not_retried_for_squads_refused_for_good(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World
) -> None:
    fpl.leagues, fpl.has_substituted = {RECORDED_LEAGUE: RESULTS}, True
    await play(scheduler)
    [run] = await runs(db, RunKind.league)
    assert (run.status, run.failed_entry_ids) == (RunStatus.partial, SUBSTITUTED)
    assert len(SUBSTITUTED) == 61
    assert await play(scheduler, 60) == []


async def test_the_retry_of_a_partial_league_asks_only_for_what_may_have_changed(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World
) -> None:
    fpl.leagues, fpl.has_substituted = {RECORDED_LEAGUE: RESULTS}, True
    down = next(entry for entry in RIVAL_IDS if entry not in SUBSTITUTED)
    fpl.answers[picks_path(down)] = unavailable()
    await play(scheduler)
    del fpl.answers[picks_path(down)]
    pages = [standings_path(RECORDED_LEAGUE, page) for page in (1, 2)]
    assert await play(scheduler, 60) == [*pages, picks_path(down)]
    first, second = await runs(db, RunKind.league)
    assert set(first.failed_entry_ids) == {down, *SUBSTITUTED}
    assert (second.status, second.failed_entry_ids) == (RunStatus.partial, SUBSTITUTED)


async def test_after_a_restart_refused_squads_are_asked_for_once_more(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, fpl: World
) -> None:
    fpl.leagues, fpl.has_substituted = {RECORDED_LEAGUE: RESULTS}, True
    await play(start())
    asked = await play(start(), 60)
    assert asked == [
        f"entry/{ME}/",
        *[standings_path(RECORDED_LEAGUE, page) for page in (1, 2)],
        *[picks_path(entry) for entry in SUBSTITUTED],
    ]
    assert await play(start(), 60) == []
    assert await outcomes(db, RunKind.league) == ["partial", "partial"]


async def test_facts_that_cannot_be_built_say_what_is_missing(
    db: AsyncSession,
    scheduler: Scheduler,
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
    api: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fpl.answers["fixtures/"] = ok([row for row in SCHEDULE if row["event"] != G + 1])
    await play(scheduler)
    missing = f"fixtures of gameweek {G + 1}"
    [entry] = await runs(db, RunKind.entry)
    assert entry.status == RunStatus.complete
    assert entry.error == str(IncompleteData(missing))
    assert await stored(db, Report) == await stored(db, StrategyResult) == []
    answer = await api.get("/api/v1/report")
    error = answer.json()["error"]
    assert (answer.status_code, error["code"]) == (503, "data_incomplete")
    assert error["details"] == {"missing": missing}

    # Attempted again only once there is new reference data. The error is then on that run.
    fpl.answers.clear()
    assert await play(scheduler, 10) == []
    assert await stored(db, Report) == []
    assert caplog.text.count(missing) == 1
    await later(clock, redis)
    assert await play(scheduler) == REFERENCE
    assert len(await stored(db, Report)) == 1
    assert [run.error for run in await runs(db)] == [None] * len(await runs(db))
    assert (await api.get("/api/v1/report")).status_code == 200


# --- A Free Hit gameweek stored before the squad given back was fetched ---

BEFORE = f"entry/{ME}/event/{G - 1}/picks/"
# Constructed: the recorded squad of G stands in for the one of the gameweek before.
EARLIER_PICKS: dict[str, Any] = json.loads(deadline_picks(ME))
EARLIER_PICKS["entry_history"] = {**EARLIER_PICKS["entry_history"], "event": G - 1}


async def play_chip(db: AsyncSession, gameweek: int) -> None:
    """Constructed: a Free Hit in `gameweek`, and no report since."""
    await db.exec(delete(ChipPlay).where(col(ChipPlay.manager_id) == ME))
    played = DEADLINE - timedelta(weeks=G - gameweek, hours=1)
    db.add(ChipPlay(manager_id=ME, name=ChipName.freehit, gameweek=gameweek, played_at=played))
    await db.exec(delete(Report))
    await db.exec(delete(StrategyResult))
    await db.commit()


async def test_the_squad_given_back_is_fetched_when_only_it_is_missing(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, fpl: World
) -> None:
    await play(start())
    await play_chip(db, G)
    fpl.answers[BEFORE] = ok(EARLIER_PICKS)
    scheduler = start()
    assert await play(scheduler) == [BEFORE]
    assert await outcomes(db, RunKind.entry) == ["complete", "complete"]
    [report] = await stored(db, Report)
    assert (report.gameweek, report.facts["squad_from_gameweek"]) == (G + 1, G - 1)
    assert await stored(db, StrategyResult) != []
    assert await play(scheduler, 10) == []


async def test_a_squad_given_back_that_fpl_never_shows_holds_up_nothing_else(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await play(start())
    await play_chip(db, G)
    await db.exec(delete(IngestionRun).where(col(IngestionRun.kind) == RunKind.league))
    await db.commit()
    fpl.answers[BEFORE] = httpx.Response(404)
    capture(caplog)
    asked = await play(start(), 120)
    assert asked.count(BEFORE) == 13
    assert POLL not in asked
    assert await outcomes(db, RunKind.league) == ["complete", "complete"]
    failed = [run for run in await runs(db, RunKind.entry) if run.status == RunStatus.failed]
    assert len(failed) == 13
    assert min(pauses(failed)) >= timedelta(minutes=5)
    assert await stored(db, Report) == []
    said = f"no report for gameweek {G + 1}: no picks for manager {ME} in gameweek {G - 1}"
    assert caplog.text.count(said) == 1
    scheduler = start()
    assert await play(scheduler, 10) == []  # the count is in the database

    # From then on it is asked for every 12 hours, next to the reference data.
    for _ in range(2):
        await later(clock, redis)
        assert await play(scheduler, 60) == [*REFERENCE, BEFORE]


async def test_a_squad_given_back_is_fetched_after_an_outage_that_used_up_the_tries(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
) -> None:
    await play(start())
    await play_chip(db, G)
    fpl.answers[""] = unavailable()  # to everything
    scheduler = start()
    during = await play(scheduler, 120)
    tried = [run for run in await runs(db, RunKind.entry) if run.status == RunStatus.failed]
    assert len(tried) == 13
    assert during == [BEFORE] * 13 * 4  # the client asks 4 times before it gives up

    fpl.answers = {BEFORE: ok(EARLIER_PICKS)}
    assert await play(scheduler, 60, every=600) == []  # ten hours
    await later(clock, redis, timedelta(hours=3))
    assert await play(scheduler) == [*REFERENCE, BEFORE]
    [report] = await stored(db, Report)
    assert report.facts["squad_from_gameweek"] == G - 1
    assert await play(scheduler, 10) == []


async def test_the_next_deadline_ends_the_tries_for_a_squad_given_back(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
) -> None:
    await play(start())
    await play_chip(db, G)
    fpl.answers[BEFORE] = httpx.Response(404)
    scheduler = start()
    assert await play(scheduler, 10) == [BEFORE] * 2

    fpl.leagues = {}
    coming = f"entry/{ME}/event/{G + 1}/picks/"
    fpl.answers[coming] = ok(recorded(f"picks_{ME}_gw{G + 1}.json"))
    [deadline] = [row["deadline_time"] for row in BOOTSTRAP["events"] if row["id"] == G + 1]
    move_to(clock, datetime.fromisoformat(deadline) + MINUTE)
    await redis.delete(BOOTSTRAP_KEY, FIXTURES_FETCHED_KEY)
    asked = await play(scheduler, 24 * 6, every=600)
    assert asked.count(f"entry/{ME}/history/") == 1
    assert BEFORE not in asked
    newest = (await runs(db, RunKind.entry))[-1]
    assert (newest.gameweek, newest.status) == (G + 1, RunStatus.complete)
    [report] = await stored(db, Report)
    assert (report.gameweek, report.squad_as_of_gameweek) == (G + 2, G + 1)


@pytest.mark.parametrize("chip", [None, G - 2])
async def test_without_a_free_hit_in_the_last_gameweek_a_complete_entry_run_is_left_alone(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, chip: int | None
) -> None:
    await play(start())
    if chip is not None:
        await play_chip(db, chip)
    assert await play(start(), 10) == []
    assert await outcomes(db, RunKind.entry) == ["complete"]
    assert len(await stored(db, Report)) == 1


# --- A rival's Free Hit whose earlier squad is not stored ---

SHARED, OF_SECOND = RIVAL_IDS[2], RIVAL_IDS[0]  # in both leagues, and in the second only


def earlier_path(entry: int) -> str:
    return f"entry/{entry}/event/{G - 1}/picks/"


def earlier_squad(entry: int) -> httpx.Response:
    """Constructed: the recorded squad of G stands in for the one of the gameweek before."""
    sent = json.loads(deadline_picks(entry))
    return ok({**sent, "entry_history": {**sent["entry_history"], "event": G - 1}})


async def rivals_play_free_hit(db: AsyncSession, *entries: int) -> None:
    """Constructed: a Free Hit in G by each, stored before the squads given back were fetched."""
    theirs = col(ManagerGameweek.manager_id).in_(entries), col(ManagerGameweek.gameweek) == G
    await db.exec(update(ManagerGameweek).where(*theirs).values(active_chip=ChipName.freehit))
    await db.exec(delete(StrategyResult))
    await db.commit()


async def free_hits_told(db: AsyncSession) -> dict[int | None, tuple[int, int]]:
    """By league, how many rivals the newest mini-league results count with each squad."""
    results = await stored(db, StrategyResult)
    last_step = max(row.generated_at for row in results)
    return {
        row.league_id: (told["earlier_squads"], told["free_hit_squads"])
        for row in results
        if row.strategy_id == "minileague" and row.generated_at == last_step
        if (told := row.facts["rival_free_hits"])
    }


async def test_a_rivals_earlier_squad_is_fetched_when_the_leagues_are_complete(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, fpl: World
) -> None:
    await play(start())
    assert await outcomes(db, RunKind.league) == ["complete", "complete"]
    await rivals_play_free_hit(db, SHARED)
    fpl.answers[earlier_path(SHARED)] = earlier_squad(SHARED)
    scheduler = start()
    assert await play(scheduler, 10) == [earlier_path(SHARED)]  # no standings, no picks of G
    assert await outcomes(db, RunKind.league) == ["complete"] * 3
    assert await free_hits_told(db) == {FIRST: (1, 0), SECOND: (1, 0)}
    assert await play(scheduler, 60) == []


async def test_a_new_free_hit_at_the_deadline_needs_no_second_run(
    db: AsyncSession, scheduler: Scheduler, play: Play, fpl: World
) -> None:
    played = {**json.loads(deadline_picks(SHARED)), "active_chip": "freehit"}
    fpl.answers = {picks_path(SHARED): ok(played), earlier_path(SHARED): earlier_squad(SHARED)}
    assert (await play(scheduler)).count(earlier_path(SHARED)) == 1
    assert await free_hits_told(db) == {FIRST: (1, 0), SECOND: (1, 0)}
    assert await play(scheduler, 60) == []


async def test_a_rivals_squad_that_cannot_be_fetched_changes_nothing_else(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
    api: httpx.AsyncClient,
) -> None:
    await play(start())
    await rivals_play_free_hit(db, SHARED)
    before = (await api.get("/api/v1/leagues")).json()
    assert {row["last_run"]["status"] for row in before["leagues"] if row["analysed"]} == {
        "complete"
    }
    fpl.answers[earlier_path(SHARED)] = httpx.Response(404)
    scheduler = start()
    asked = await play(scheduler, 120)
    assert asked == [earlier_path(SHARED)] * 13
    failed = [run for run in await runs(db, RunKind.league) if run.status == RunStatus.failed]
    assert len(failed) == 13
    assert min(pauses(failed)) >= timedelta(minutes=5)
    after = (await api.get("/api/v1/leagues")).json()
    assert (after["leagues"], after["partial"]) == (before["leagues"], None)
    # The facts step ran in the first of those ticks, and says which squad it counts.
    assert await free_hits_told(db) == {FIRST: (0, 1), SECOND: (0, 1)}
    assert await play(start(), 10) == []  # the count is in the database

    for _ in range(2):
        await later(clock, redis)
        assert await play(scheduler, 60) == [*REFERENCE, earlier_path(SHARED)]


async def test_a_rivals_squad_is_fetched_after_an_outage_that_used_up_the_tries(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
) -> None:
    await play(start())
    await rivals_play_free_hit(db, SHARED)
    fpl.answers[""] = unavailable()
    scheduler = start()
    assert await play(scheduler, 120) == [earlier_path(SHARED)] * 13 * 4

    fpl.answers = {earlier_path(SHARED): earlier_squad(SHARED)}
    assert await play(scheduler, 60, every=600) == []  # ten hours
    await later(clock, redis, timedelta(hours=3))
    assert await play(scheduler) == [*REFERENCE, earlier_path(SHARED)]
    assert await free_hits_told(db) == {FIRST: (1, 0), SECOND: (1, 0)}
    assert await play(scheduler, 10) == []


async def test_a_rivals_squad_stored_beside_one_that_fails_is_used(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, fpl: World
) -> None:
    await play(start())
    await rivals_play_free_hit(db, SHARED, OF_SECOND)
    fpl.answers[earlier_path(SHARED)] = earlier_squad(SHARED)
    scheduler = start()
    first, second = sorted([SHARED, OF_SECOND])
    assert await play(scheduler, 7) == [earlier_path(first), earlier_path(second)]
    assert await free_hits_told(db) == {FIRST: (1, 0), SECOND: (1, 1)}
    # Only the other one is asked for from then on.
    assert set(await play(scheduler, 120)) == {earlier_path(OF_SECOND)}


async def test_the_next_deadline_ends_the_tries_for_a_rivals_squad(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
) -> None:
    await play(start())
    await rivals_play_free_hit(db, SHARED)
    scheduler = start()
    assert set(await play(scheduler, 10)) == {earlier_path(SHARED)}
    fpl.leagues = {}
    fpl.answers[f"entry/{ME}/event/{G + 1}/picks/"] = ok(recorded(f"picks_{ME}_gw{G + 1}.json"))
    [deadline] = [row["deadline_time"] for row in BOOTSTRAP["events"] if row["id"] == G + 1]
    move_to(clock, datetime.fromisoformat(deadline) + MINUTE)
    await redis.delete(BOOTSTRAP_KEY, FIXTURES_FETCHED_KEY)
    assert earlier_path(SHARED) not in await play(scheduler, 24 * 6, every=600)


# --- Restarts ---


@pytest.mark.parametrize("left", [RunStatus.pending, RunStatus.running])
@pytest.mark.parametrize(
    ("kind", "target", "gameweek"),
    [
        (RunKind.reference, None, None),
        (RunKind.reference, None, G),
        (RunKind.entry, ME, G),
        (RunKind.league, FIRST, G),
    ],
)
async def test_runs_of_a_killed_process_are_failed_before_the_first_tick(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    fpl: World,
    clock: FakeClock,
    left: RunStatus,
    kind: RunKind,
    target: int | None,
    gameweek: int | None,
) -> None:
    begun = clock.utc_now() - 10 * MINUTE
    old = IngestionRun(
        kind=kind, target_id=target, gameweek=gameweek, status=left, started_at=begun
    )
    db.add(old)
    await db.commit()
    seen: list[tuple[str, str | None]] = []

    async def look() -> None:
        found = next(run for run in await runs(db) if run.id == old.id)
        seen.append((found.status, found.error))

    fpl.before_answer = look  # runs at the first request
    with pytest.raises(Stop):
        await start(ticks=7).run()
    assert seen == [("failed", "interrupted by restart")]
    [again] = [run for run in await runs(db) if run.id == old.id]
    assert again.finished_at is not None and again.started_at == begun


async def test_a_run_before_the_season_is_not_refused_after_a_restart(
    db: AsyncSession, start: Callable[..., Scheduler], clock: FakeClock
) -> None:
    move_to(clock, datetime(2026, 7, 1, tzinfo=UTC))
    begun = clock.utc_now() - 10 * MINUTE
    db.add(IngestionRun(kind=RunKind.reference, status=RunStatus.running, started_at=begun))
    await db.commit()
    with pytest.raises(Stop):
        await start(ticks=7).run()
    assert await outcomes(db, RunKind.reference) == ["failed", "complete"]


async def killed_at(
    db: AsyncSession, scheduler: Scheduler, fpl: World, path: str, kind: RunKind
) -> None:
    """The process ends while FPL answers `path`, without the time to end its run."""
    fpl.answers[path] = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await scheduler.tick()
    fpl.answers.clear()
    newest = (await runs(db, kind))[-1]
    assert (newest.status, newest.error) == ("failed", "interrupted")
    as_left = update(IngestionRun).where(col(IngestionRun.id) == newest.id)
    await db.exec(as_left.values(status=RunStatus.running, error=None, finished_at=None))
    await db.commit()


async def test_a_restart_during_the_leagues_continues_there(
    db: AsyncSession, start: Callable[..., Scheduler], fpl: World
) -> None:
    await killed_at(db, start(), fpl, picks_path(RIVAL_IDS[1]), RunKind.league)
    assert await outcomes(db, RunKind.league) == ["complete", "running"]
    before = len(fpl.requests)

    with pytest.raises(Stop):
        await start(ticks=8).run()

    # One request says which leagues are mine now. No stored squad is fetched again.
    assert fpl.paths[before:] == [
        f"entry/{ME}/",
        standings_path(SECOND),
        picks_path(RIVAL_IDS[1]),
    ]
    assert await outcomes(db, RunKind.entry) == ["complete"]
    assert await outcomes(db, RunKind.league) == ["complete", "failed", "complete"]
    assert len(await stored(db, Report)) == 1
    assert (await db.exec(select(func.count()).select_from(LeagueEntry))).one() == 4 + 5
    owners = await db.exec(select(GameweekPick.manager_id).distinct())
    assert set(owners) == {ME, *RIVAL_IDS[:5]}


async def test_a_restart_during_the_entry_run_continues_there(
    db: AsyncSession, start: Callable[..., Scheduler], fpl: World
) -> None:
    await killed_at(db, start(), fpl, f"entry/{ME}/transfers/", RunKind.entry)
    before = len(fpl.requests)
    with pytest.raises(Stop):
        await start(ticks=8).run()
    after = fpl.paths[before:]
    assert after[:5] == [POLL, *OWN_ENTRY]  # and the reference data is not forced again
    assert REFERENCE[0] not in after
    assert await outcomes(db, RunKind.entry) == ["failed", "complete"]
    assert await outcomes(db, RunKind.league) == ["complete", "complete"]
    assert len(await stored(db, Report)) == 1


async def test_a_league_i_have_left_is_not_ingested_after_a_restart(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, fpl: World
) -> None:
    await killed_before_the_leagues(start(), fpl)
    del fpl.leagues[SECOND]
    asked = await play(start(), 20)
    assert standings_path(FIRST) in asked and standings_path(SECOND) not in asked
    assert asked.count(f"entry/{ME}/") == 1


async def killed_before_the_leagues(scheduler: Scheduler, fpl: World) -> None:
    fpl.answers["leagues-classic/"] = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await scheduler.tick()
    fpl.answers.clear()


@pytest.mark.parametrize("failure", ["down", "unknown", "write"])
async def test_asking_for_my_leagues_after_a_restart_is_limited(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    clock: FakeClock,
    fpl: World,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    await killed_before_the_leagues(start(), fpl)
    scheduler, asked = start(), list[tuple[float, int]]()

    async def no_write(*_: Any, **__: Any) -> None:
        raise OperationalError("INSERT", {}, Exception("the connection is lost"))

    if failure == "write":
        monkeypatch.setattr("app.ingest.leagues.upsert", no_write)
    else:
        fpl.answers[f"entry/{ME}/"] = httpx.Response(503 if failure == "down" else 404)
    for _ in range(4 * 60):
        before = len(fpl.requests)
        try:
            await scheduler.tick()
        except OperationalError:
            assert failure == "write"
        sent = fpl.paths[before:]
        if sent:
            assert set(sent) == {f"entry/{ME}/"}
            asked.append((clock.now, len(sent)))
        clock.now += 60
    # When FPL is down, the client itself sends each request four times.
    assert [sent for _, sent in asked] == [4 if failure == "down" else 1] * 12
    assert all(later - earlier >= 300 for (earlier, _), (later, _) in pairwise(asked))
    assert await outcomes(db, RunKind.league) == ["failed"]


async def test_my_leagues_are_found_once_fpl_answers_again(
    db: AsyncSession, start: Callable[..., Scheduler], play: Play, fpl: World
) -> None:
    await killed_before_the_leagues(start(), fpl)
    scheduler = start()
    fpl.answers[f"entry/{ME}/"] = unavailable()
    await play(scheduler, 10)
    fpl.answers.clear()
    await play(scheduler, 6)
    assert await outcomes(db, RunKind.league) == ["failed", "complete", "complete"]


@pytest.mark.parametrize("left", ["a refused squad", "no tries"])
async def test_what_is_known_of_the_leagues_ends_with_the_gameweek(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    client: FplClient,
    clock: FakeClock,
    redis: Redis,
    fpl: World,
    left: str,
) -> None:
    refused = RIVAL_IDS[2]
    fpl.leagues = {FIRST: [MINE, *RIVALS[2:5]]}
    await killed_before_the_leagues(start(), fpl)
    scheduler = start()
    fpl.answers[f"entry/{ME}/"] = unavailable()
    await play(scheduler, 10 if left == "a refused squad" else 120)
    if left == "a refused squad":
        fpl.answers = {picks_path(refused): httpx.Response(404)}
        assert picks_path(refused) in await play(scheduler, 10)
        assert await outcomes(db, RunKind.league) == ["failed", "partial"]
    assert await play(scheduler, 60) == []  # what is known now stops every request

    # The command line stores the next squad, so the scheduler has to ask for my leagues itself.
    following = G + 1
    mine = f"entry/{ME}/event/{following}/picks/"
    fpl.answers = {mine: ok(recorded(f"picks_{ME}_gw{following}.json"))}
    [deadline] = [
        event["deadline_time"] for event in BOOTSTRAP["events"] if event["id"] == following
    ]
    move_to(clock, datetime.fromisoformat(deadline) + MINUTE)
    cache = TtlCache(redis, monotonic=clock.monotonic)
    await refresh_reference(db, client, cache, force=True, now=clock.utc_now)
    assert (await refresh_entry(db, client, ME, size_cap=100, now=clock.utc_now)).status == (
        RunStatus.complete
    )
    asked = await play(scheduler)
    assert asked[:2] == [f"entry/{ME}/", standings_path(FIRST)]
    assert f"entry/{refused}/event/{following}/picks/" in asked


@pytest.mark.parametrize("kind", [RunKind.reference, RunKind.entry, RunKind.league])
async def test_a_run_that_could_not_be_ended_is_failed_at_the_next_tick(
    db: AsyncSession,
    scheduler: Scheduler,
    play: Play,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    kind: RunKind,
) -> None:
    by_hand = IngestionRun(
        kind=RunKind.league, target_id=999, status=RunStatus.running, started_at=clock.utc_now()
    )
    db.add(by_hand)
    await db.commit()

    async def lost(
        session: AsyncSession, run: IngestionRun, status: RunStatus, **more: Any
    ) -> None:
        if run.kind == kind and status != RunStatus.running:
            raise OperationalError("UPDATE", {}, Exception("the connection is lost"))
        await move_run(session, run, status, **more)

    with monkeypatch.context() as broken:
        broken.setattr("app.ingest.runs.move_run", lost)
        with pytest.raises(OperationalError):
            await scheduler.tick()
    left = (await runs(db, kind))[-1]
    assert left.status == RunStatus.running

    clock.now += 60
    failed_at = clock.utc_now()
    await play(scheduler)
    [ended] = [run for run in await runs(db) if run.id == left.id]
    assert (ended.status, ended.error) == (RunStatus.failed, "interrupted")
    assert ended.finished_at == failed_at

    await play(scheduler, 10)
    again = [
        run for run in await runs(db, kind) if run.target_id == left.target_id and run != ended
    ]
    # At first there is nothing stored, so the deadline has yet to have its own refresh.
    assert [run.status for run in again] == ["complete"] * (2 if kind == RunKind.reference else 1)
    assert again[0].started_at - failed_at >= timedelta(minutes=5)
    [other] = [run for run in await runs(db) if run.id == by_hand.id]
    assert other.status == RunStatus.running  # it may be a command that is still at work


async def test_a_squad_refreshed_by_hand_gets_the_rest(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    client: FplClient,
    redis: Redis,
    clock: FakeClock,
    fpl: World,
) -> None:
    """The command line stored the squad, on reference data from before the deadline."""
    move_to(clock, DEADLINE - MINUTE)
    cache = TtlCache(redis, monotonic=clock.monotonic)
    await refresh_reference(db, client, cache, now=clock.utc_now)
    move_to(clock, PUBLISHED)
    await refresh_entry(db, client, ME, size_cap=100, now=clock.utc_now)
    asked = await play(start(), 3)
    assert asked[:4] == [*REFERENCE, f"entry/{ME}/", standings_path(FIRST)]
    assert POLL not in asked
    assert await outcomes(db, RunKind.league) == ["complete", "complete"]
    assert len(await stored(db, Report)) == 1


async def test_a_changed_threshold_reaches_the_verdicts_at_the_next_start(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    play: Play,
    environment: pytest.MonkeyPatch,
) -> None:
    await play(start())
    environment.setenv("DELTAXI_TEMPLATE_OWNERSHIP_PCT", "60")
    assert await play(start(), 3) == []
    template = [row for row in await stored(db, StrategyResult) if row.strategy_id == "template"]
    assert len(template) == 2


# --- The loop ---


async def test_ticks_never_overlap(
    start: Callable[..., Scheduler], monkeypatch: pytest.MonkeyPatch, clock: FakeClock, fpl: World
) -> None:
    scheduler = start(ticks=4)
    tick, events = scheduler.tick, list[str]()

    async def watched() -> None:
        events.append("begin")
        await tick()
        events.append("end")

    monkeypatch.setattr(scheduler, "tick", watched)
    monkeypatch.setattr(fake_fpl, "RESPONSE_SECONDS", 30)  # a tick longer than the interval
    with pytest.raises(Stop):
        await scheduler.run()
    assert events == ["begin", "end"] * 4
    assert fpl.most_active == 1
    assert clock.sleeps.count(60) == 3


async def test_an_unexpected_error_ends_the_tick_and_not_the_loop(
    db: AsyncSession,
    start: Callable[..., Scheduler],
    fpl: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def bug() -> None:
        raise LookupError("private " + "words")

    fpl.before_answer = bug
    with pytest.raises(Stop):
        await start(ticks=8).run()
    assert "LookupError" in caplog.text
    assert "private words" not in caplog.text
    assert await outcomes(db, RunKind.league) == ["complete", "complete"]


async def test_the_database_may_come_up_after_the_app(
    start: Callable[..., Scheduler],
    closed_port: int,
    app_engine: AsyncEngine,
    db: AsyncSession,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    begun = clock.utc_now() - 10 * MINUTE
    db.add(IngestionRun(kind=RunKind.reference, status=RunStatus.running, started_at=begun))
    await db.commit()
    down = create_engine(f"postgresql+psycopg://127.0.0.1:{closed_port}/x")
    engines = [down]
    monkeypatch.setattr(
        "app.scheduler.open_session",
        lambda _: open_session(engines.pop() if engines else app_engine),
    )
    with pytest.raises(Stop):
        await start(ticks=8).run()
    assert await outcomes(db, RunKind.reference) == ["failed", "complete", "complete"]
    await down.dispose()


async def test_without_an_entry_id_it_does_nothing(
    start: Callable[..., Scheduler],
    environment: pytest.MonkeyPatch,
    fpl: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    environment.setenv("DELTAXI_ENTRY_ID", "")
    idle = start()
    capture(caplog)
    await idle.run()  # returns
    assert fpl.requests == []
    assert caplog.text.count("DELTAXI_ENTRY_ID") == 1


@pytest.fixture
def app_with_scheduler(
    environment: pytest.MonkeyPatch, redis: Redis, fpl: World, clock: FakeClock
) -> pytest.MonkeyPatch:
    environment.setenv("DELTAXI_SCHEDULER_ENABLED", "true")
    environment.setenv("DELTAXI_ENTRY_ID", str(ME))
    environment.setattr(main, "FplClient", lambda _: make_client(fpl, redis))
    environment.setattr(main, "utc_now", clock.utc_now)
    return environment


async def test_the_app_starts_and_stops_with_the_scheduler(
    db: AsyncSession, app_with_scheduler: pytest.MonkeyPatch, fpl: World
) -> None:
    """Stopped in the middle of a request, it leaves no task behind and no run open."""
    before = asyncio.all_tasks()
    asked, never = asyncio.Event(), asyncio.Event()

    async def hang() -> None:
        asked.set()
        await never.wait()

    fpl.before_answer = hang
    async with running(main.create_app()) as http:
        assert (await http.get("/api/v1/health")).status_code == 200
        await asyncio.wait_for(asked.wait(), timeout=10)
    assert asyncio.all_tasks() == before
    [run] = await runs(db)
    assert (run.status, run.error) == (RunStatus.failed, "interrupted")


async def test_the_app_runs_without_the_scheduler_when_told(
    app_with_scheduler: pytest.MonkeyPatch, fpl: World
) -> None:
    app_with_scheduler.setenv("DELTAXI_SCHEDULER_ENABLED", "false")
    before = asyncio.all_tasks()
    async with running(main.create_app()) as http:
        await http.get("/api/v1/health")
        assert asyncio.all_tasks() == before
    assert fpl.requests == []
