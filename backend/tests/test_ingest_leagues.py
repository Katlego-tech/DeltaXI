"""Discovering and ingesting mini-leagues over the recorded league of one public entry.

The recorded picks are those of a finished gameweek, so they are not deadline picks. Fetching them
needs `force`, except where a test says otherwise.
"""

import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fake_fpl import FETCHED_AT, FakeClock, FakeFpl, ok, recorded
from ingest_rows import stored
from league_example import get
from redis.asyncio import Redis
from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import TtlCache
from app.fpl_client import EntryPicksResponse, EntryResponse, FplClient, Pick
from app.ingest import GameweekNotLive, RunInProgress, StandingsNotStored
from app.ingest import leagues as leagues_module
from app.ingest.entry import refresh_entry
from app.ingest.leagues import discover_leagues, ingest_league, ingest_leagues
from app.ingest.lineup import deadline_lineup
from app.ingest.reference import refresh_reference
from app.metrics import league_metrics
from app.models import (
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    ManagerGameweek,
    MiniLeague,
    Player,
    PlayerGameweekSnapshot,
    RunKind,
    RunStatus,
)
from app.snapshots import read_picks, read_snapshot

ME = 1
LEAGUE = 1338122
G = 15
CAP = 100
ENTRY: dict[str, Any] = json.loads(recorded("entry_1.json"))
PAGES: list[dict[str, Any]] = [
    json.loads(recorded(f"standings_{LEAGUE}_p{page}.json")) for page in (1, 2)
]
RESULTS: list[dict[str, Any]] = [row for page in PAGES for row in page["standings"]["results"]]
MINE = next(row for row in RESULTS if row["entry"] == ME)
RIVALS = [row for row in RESULTS if row["entry"] != ME]
SMALL = [MINE, *RIVALS[:5]]  # five rivals of the recorded league
UNAVAILABLE = [503] * 4  # one request and its three retries
LIMITED = [429] * 5

type Ingest = Callable[..., Any]


def picks_of(entry: int) -> dict[str, Any]:
    return json.loads(recorded(f"picks_{entry}_gw{G}.json"))


def picks_path(row: dict[str, Any], gameweek: int = G) -> str:
    return f"entry/{row['entry']}/event/{gameweek}/picks/"


def standings(
    rows: list[dict[str, Any]], *, page: int = 1, has_next: bool = False, league: int = LEAGUE
) -> httpx.Response:
    return ok(
        {
            "league": {**PAGES[0]["league"], "id": league},
            "standings": {"has_next": has_next, "page": page, "results": rows},
        }
    )


def statuses(codes: list[int]) -> list[httpx.Response]:
    return [httpx.Response(code) for code in codes]


@pytest.fixture
async def ready(
    db: AsyncSession, client: FplClient, redis: Redis, clock: FakeClock, fpl: FakeFpl
) -> None:
    """My squad of gameweek 15 and my leagues are stored; one week ago is now."""
    clock.now -= timedelta(days=7).total_seconds()
    cache = TtlCache(redis, monotonic=clock.monotonic)
    assert (await refresh_reference(db, client, cache, now=clock.utc_now)).status == "complete"
    run = await refresh_entry(db, client, ME, size_cap=CAP, now=clock.utc_now)
    assert (run.status, run.gameweek) == ("complete", G)
    fpl.requests.clear()


@pytest.fixture
def ingest(
    ready: None, db: AsyncSession, client: FplClient, redis: Redis, clock: FakeClock
) -> Ingest:
    async def run(league: int = LEAGUE, gw: int = G, **options: Any) -> IngestionRun:
        options = {"size_cap": CAP, "force": True, "now": clock.utc_now, **options}
        return await ingest_league(db, client, redis, league, gw, **options)

    return run


@pytest.fixture
async def a_week_later(ready: None, client: FplClient, clock: FakeClock, fpl: FakeFpl) -> None:
    """Gameweek 16 is the current one."""
    clock.now += timedelta(days=7).total_seconds()
    await client.get_bootstrap()
    fpl.requests.clear()


async def seed_standings(db: AsyncSession, gameweek: int, rows: list[dict[str, Any]]) -> None:
    """The recorded entries with other numbers than FPL would send now."""
    known = set(await db.exec(select(Manager.id)))
    db.add_all(
        Manager(
            id=row["entry"],
            entry_name="Before",
            player_name="Before",
            is_me=False,
            updated_at=FETCHED_AT,
        )
        for row in rows
        if row["entry"] not in known
    )
    await db.flush()
    db.add_all(
        LeagueEntry(
            league_id=LEAGUE,
            manager_id=row["entry"],
            gameweek=gameweek,
            rank=rank,
            last_rank=rank + 1,
            total=row["total"] - 100,
            event_total=row["event_total"] + 1,
        )
        for rank, row in enumerate(rows, start=1)
    )
    await db.commit()


async def owners(db: AsyncSession) -> set[int]:
    return set(await db.exec(select(GameweekPick.manager_id).distinct()))


async def count(db: AsyncSession, table: Any) -> int:
    return (await db.exec(select(func.count()).select_from(table))).one()


async def league_runs(db: AsyncSession) -> list[IngestionRun]:
    return [run for run in await stored(db, IngestionRun) if run.kind == RunKind.league]


# --- Discovery ---


async def test_leagues_are_discovered_from_an_entry_already_fetched(
    db: AsyncSession, client: FplClient, fpl: FakeFpl
) -> None:
    entry = EntryResponse.model_validate_json(recorded("entry_1.json"))
    leagues = await discover_leagues(db, client, ME, entry, size_cap=CAP, now=FETCHED_AT)
    await db.commit()
    assert fpl.requests == []
    sent = {league["id"]: league for league in ENTRY["leagues"]["classic"]}
    assert {league.id for league in leagues} == set(sent)
    for league in await stored(db, MiniLeague):
        size, kind = sent[league.id]["rank_count"], sent[league.id]["league_type"]
        expected = "skipped_public" if kind == "s" else "skipped_size" if size > CAP else "eligible"
        assert (league.size, league.eligibility) == (size, expected)


async def test_discovery_alone_costs_one_request_and_never_reads_standings(
    db: AsyncSession, client: FplClient, fpl: FakeFpl
) -> None:
    leagues = await discover_leagues(db, client, ME, size_cap=CAP, now=FETCHED_AT)
    assert len(leagues) == len(ENTRY["leagues"]["classic"])
    assert fpl.paths == ["entry/1/"]


# --- One league ---


async def test_a_whole_league_is_stored(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, redis: Redis
) -> None:
    run = await ingest()
    assert (run.status, run.error, run.failed_entry_ids) == (RunStatus.complete, None, [])
    assert (run.kind, run.target_id, run.gameweek) == (RunKind.league, LEAGUE, G)
    # The design's formula: the standings pages, and one request for each entry but mine.
    assert run.request_count == len(fpl.requests) == 2 + 79
    assert fpl.paths == [
        f"leagues-classic/{LEAGUE}/standings/?page_standings=1",
        f"leagues-classic/{LEAGUE}/standings/?page_standings=2",
        *(picks_path(row) for row in RIVALS),
    ]

    entries = {entry.manager_id: entry for entry in await stored(db, LeagueEntry)}
    assert len(entries) == 80
    for row in RESULTS:
        entry = entries[row["entry"]]
        assert (entry.league_id, entry.gameweek) == (LEAGUE, G)
        assert (entry.rank, entry.last_rank) == (row["rank"], row["last_rank"])
        assert (entry.total, entry.event_total) == (row["total"], row["event_total"])

    managers = {manager.id: manager for manager in await stored(db, Manager)}
    assert len(managers) == 80
    for row in RIVALS:
        manager = managers[row["entry"]]
        assert (manager.entry_name, manager.player_name) == (row["entry_name"], row["player_name"])
        assert (manager.is_me, manager.started_event) == (False, None)
    assert (managers[ME].is_me, managers[ME].started_event) == (True, ENTRY["started_event"])

    assert await count(db, GameweekPick) == 80 * 15
    rival = RIVALS[0]["entry"]
    sent = picks_of(rival)
    gameweek = await db.get_one(ManagerGameweek, (rival, G))
    assert gameweek.points == sent["entry_history"]["points"]
    assert gameweek.active_chip == sent["active_chip"]

    metrics = await read_snapshot(redis, LEAGUE, G)
    assert metrics is not None and run.finished_at is not None
    assert metrics.computed_at.microsecond == 0
    ids = [row["entry"] for row in RESULTS]
    direct = league_metrics(LEAGUE, G, await read_picks(db, G, ids), ME, ids, metrics.computed_at)
    assert metrics == direct
    assert (metrics.status, metrics.n_entries) == ("complete", 80)


async def test_every_stored_squad_has_its_gameweek_row_with_the_chip(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    """Without that row a missing chip would read as no chip played."""
    chips = {row["entry"]: picks_of(row["entry"])["active_chip"] for row in RESULTS}
    boosted = [row for row in RIVALS if chips[row["entry"]] == "bboost"]
    assert len(boosted) == 2  # the only chips anyone in the recorded league played
    rows = [MINE, *boosted, *(row for row in RIVALS if row not in boosted)][:5]
    fpl.queue = [standings(rows), *(ok(picks_of(row["entry"])) for row in rows[1:4])]
    fpl.queue.append(httpx.Response(404))
    assert (await ingest()).status == RunStatus.partial

    gameweeks = {
        row.manager_id: row for row in await stored(db, ManagerGameweek) if row.gameweek == G
    }
    assert set(gameweeks) == await owners(db) == {row["entry"] for row in rows[:4]}
    assert {entry: row.active_chip for entry, row in gameweeks.items()} == {
        row["entry"]: chips[row["entry"]] for row in rows[:4]
    }


async def test_picks_and_gameweek_row_of_a_rival_are_one_transaction(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fails(*_: Any) -> None:
        raise RuntimeError("the database refused the picks")

    monkeypatch.setattr(leagues_module, "store_picks", fails)
    fpl.queue = [standings(SMALL)]
    with pytest.raises(RuntimeError):
        await ingest()
    assert await db.get(ManagerGameweek, (SMALL[1]["entry"], G)) is None


async def test_running_again_refetches_only_the_standings(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings(SMALL)]
    await ingest()
    before = [await count(db, table) for table in (GameweekPick, LeagueEntry, Manager)]
    fpl.requests.clear()
    moved = [{**row, "rank": row["rank"] + 1} for row in SMALL]
    fpl.queue = [standings(moved)]
    again = await ingest()
    assert (again.status, again.request_count) == (RunStatus.complete, 1)
    assert len(fpl.requests) == 1
    after = [await count(db, table) for table in (GameweekPick, LeagueEntry, Manager)]
    assert after == before == [6 * 15, 6, 6]
    ranks = {entry.manager_id: entry.rank for entry in await stored(db, LeagueEntry)}
    assert ranks == {row["entry"]: row["rank"] for row in moved}


async def test_a_league_of_only_me_completes_without_picks_requests(
    ingest: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings([MINE])]
    run = await ingest()
    assert (run.status, run.request_count) == (RunStatus.complete, 1)


async def test_a_league_that_grew_past_the_cap_is_skipped(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, redis: Redis
) -> None:
    run = await ingest(size_cap=60)
    assert (run.status, run.request_count) == (RunStatus.complete, 2)
    assert all("standings" in path for path in fpl.paths)
    league = await db.get_one(MiniLeague, LEAGUE)
    assert (league.eligibility, league.size) == (LeagueEligibility.skipped_size, 80)
    assert await count(db, LeagueEntry) == 0
    assert await read_snapshot(redis, LEAGUE, G) is None


async def test_reading_stops_as_soon_as_the_cap_is_passed(ingest: Ingest, fpl: FakeFpl) -> None:
    fpl.queue = [standings(RESULTS[:50], has_next=True)]
    assert (await ingest(size_cap=49)).request_count == 1


async def test_a_league_exactly_at_the_cap_is_ingested(ingest: Ingest, fpl: FakeFpl) -> None:
    fpl.queue = [standings(SMALL)]
    assert (await ingest(size_cap=6)).request_count == 6


@pytest.mark.parametrize("league", [314, 1524, 999_999])  # public, oversized, unknown
async def test_only_an_eligible_league_can_be_ingested(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, league: int
) -> None:
    with pytest.raises(ValueError, match=str(league)):
        await ingest(league)
    assert fpl.requests == []
    assert await league_runs(db) == []


# --- Refusals ---


@pytest.mark.parametrize("gameweek", [G + 1, 39])
async def test_a_gameweek_that_is_not_live_is_refused(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, gameweek: int
) -> None:
    with pytest.raises(GameweekNotLive, match=str(gameweek)):
        await ingest(gw=gameweek)
    assert fpl.requests == []
    assert await league_runs(db) == []


async def test_a_run_already_going_is_refused(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    db.add(
        IngestionRun(
            kind=RunKind.league,
            target_id=LEAGUE,
            gameweek=G,
            status=RunStatus.running,
            started_at=FETCHED_AT,
        )
    )
    await db.commit()
    with pytest.raises(RunInProgress):
        await ingest()
    assert fpl.requests == []


async def test_picks_of_a_finished_gameweek_are_not_fetched_for_the_first_time(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, caplog: pytest.LogCaptureFixture
) -> None:
    fpl.queue = [standings(SMALL)]
    run = await ingest(force=False)
    assert run.status == RunStatus.failed
    assert run.error is not None and "gameweek 15 has finished" in run.error
    assert run.failed_entry_ids == [row["entry"] for row in SMALL[1:]]
    assert run.request_count == 1
    assert "gameweek_finished" in caplog.text
    assert await owners(db) == {ME}


async def test_picks_stored_before_the_gameweek_finished_still_count(
    ingest: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings(SMALL[:4])]
    await ingest()
    fpl.queue = [standings(SMALL[:4])]
    assert (await ingest(force=False)).status == RunStatus.complete
    fpl.queue = [standings(SMALL)]
    run = await ingest(force=False)
    assert run.status == RunStatus.partial
    assert run.failed_entry_ids == [row["entry"] for row in SMALL[4:]]


@pytest.fixture
async def unfinished(ready: None, client: FplClient, fpl: FakeFpl) -> None:
    """Seen live on 2026-12-22: substitutions made while `finished` was still false."""
    bootstrap = json.loads(recorded("bootstrap-static.json"))
    for gameweek in bootstrap["events"]:
        gameweek["finished"] = False
    fpl.queue = [ok(bootstrap)]
    await client.get_bootstrap(force=True)
    fpl.requests.clear()


# --- Only deadline lineups are stored ---

SUBSTITUTED = [row for row in RIVALS if picks_of(row["entry"])["automatic_subs"]]
UNTOUCHED = [row for row in RIVALS if not picks_of(row["entry"])["automatic_subs"]]


def rows_of(picks: list[Pick]) -> set[tuple[int, int, int, bool, bool]]:
    return {
        (pick.element, pick.position, pick.multiplier, pick.is_captain, pick.is_vice_captain)
        for pick in picks
    }


async def squads(db: AsyncSession) -> dict[int, set[tuple[int, int, int, bool, bool]]]:
    """What is stored, in the shape of `rows_of`."""
    found: dict[int, set[tuple[int, int, int, bool, bool]]] = {}
    for pick in await stored(db, GameweekPick):
        row = (
            pick.element_id,
            pick.position,
            pick.multiplier,
            pick.is_captain,
            pick.is_vice_captain,
        )
        found.setdefault(pick.manager_id, set()).add(row)
    return found


async def test_no_substituted_squad_of_the_league_is_stored(
    db: AsyncSession,
    unfinished: None,
    ingest: Ingest,
    caplog: pytest.LogCaptureFixture,
) -> None:
    run = await ingest(force=False)
    assert len(SUBSTITUTED) == 61
    assert (run.status, run.request_count) == (RunStatus.partial, 2 + 79)
    assert run.failed_entry_ids == [row["entry"] for row in SUBSTITUTED]
    assert caplog.text.count("substituted: ") == 61
    assert await squads(db) == {
        row["entry"]: rows_of(EntryPicksResponse.model_validate(picks_of(row["entry"])).picks)
        for row in [MINE, *UNTOUCHED]
    }


async def test_force_stores_the_deadline_lineup_of_the_whole_league(
    db: AsyncSession, ingest: Ingest, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    assert (await ingest()).status == RunStatus.complete
    assert f"league {LEAGUE} gameweek {G}: 61 squads restored" in caplog.text
    positions = {player.id: player.position for player in await stored(db, Player)}
    found = await squads(db)
    assert len(found) == 80
    for entry, squad in found.items():
        sent = EntryPicksResponse.model_validate(picks_of(entry))
        assert squad == rows_of(deadline_lineup(sent, positions))
        assert sum(slot <= 11 and multiplier > 0 for _, slot, multiplier, *_ in squad) == 11
        total = {"bboost": 16, "3xc": 13}.get(sent.active_chip or "", 12)
        assert sum(multiplier for _, _, multiplier, *_ in squad) == total


async def test_force_restores_a_triple_captain(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    """Nobody in the recorded league played it, so the chip is added to a recorded squad."""
    rival = SUBSTITUTED[0]["entry"]
    fpl.queue = [standings([MINE, SUBSTITUTED[0]]), ok({**picks_of(rival), "active_chip": "3xc"})]
    assert (await ingest()).status == RunStatus.complete
    squad = (await squads(db))[rival]
    assert sum(multiplier for _, _, multiplier, *_ in squad) == 13
    assert [multiplier for *_, multiplier, captain, _ in squad if captain] == [3]


def with_picks(entry: int, change: Callable[[list[dict[str, Any]]], None]) -> httpx.Response:
    body = picks_of(entry)
    change(body["picks"])
    return ok(body)


def repeated_element(picks: list[dict[str, Any]]) -> None:
    picks[14]["element"] = picks[13]["element"]


def two_captains(picks: list[dict[str, Any]]) -> None:
    next(pick for pick in picks if not pick["is_captain"])["is_captain"] = True


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("change", [repeated_element, two_captains])
async def test_an_impossible_squad_fails_only_that_entry(
    db: AsyncSession,
    unfinished: None,
    ingest: Ingest,
    fpl: FakeFpl,
    redis: Redis,
    change: Callable[[list[dict[str, Any]]], None],
    force: bool,
) -> None:
    broken, good = UNTOUCHED[:2]
    fpl.queue = [standings([MINE, broken, good]), with_picks(broken["entry"], change)]
    run = await ingest(force=force)
    assert (run.status, run.failed_entry_ids) == (RunStatus.partial, [broken["entry"]])
    assert await owners(db) == {ME, good["entry"]}
    assert await db.get(ManagerGameweek, (broken["entry"], G)) is None
    metrics = await read_snapshot(redis, LEAGUE, G)
    assert metrics is not None and metrics.n_entries == 2


async def test_a_promoted_vice_captain_is_a_substitution_too(
    db: AsyncSession,
    unfinished: None,
    ingest: Ingest,
    fpl: FakeFpl,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Never recorded without a substitution, so the doubling is moved here."""

    def promote(picks: list[dict[str, Any]]) -> None:
        for pick in picks:
            if pick["is_captain"] or pick["is_vice_captain"]:
                pick["multiplier"] = 2 if pick["is_vice_captain"] else 1

    rival = UNTOUCHED[0]["entry"]
    league = standings([MINE, *UNTOUCHED[:2]])
    fpl.queue = [league, with_picks(rival, promote)]
    run = await ingest(force=False)
    assert (run.status, run.failed_entry_ids) == (RunStatus.partial, [rival])
    assert "substituted: " in caplog.text
    assert rival not in await owners(db)

    fpl.queue = [league, with_picks(rival, promote)]
    assert (await ingest()).status == RunStatus.complete
    sent = EntryPicksResponse.model_validate(picks_of(rival))
    assert (await squads(db))[rival] == rows_of(sent.picks)


# --- A gameweek before the current one ---


async def dumped(db: AsyncSession, table: Any) -> list[dict[str, Any]]:
    return sorted((row.model_dump() for row in await stored(db, table)), key=str)


async def test_an_earlier_gameweek_keeps_its_standings_even_when_the_run_fails(
    db: AsyncSession, a_week_later: None, ingest: Ingest, fpl: FakeFpl
) -> None:
    await seed_standings(db, 14, SMALL)
    before = await dumped(db, LeagueEntry), await dumped(db, Manager)
    fpl.queue = [*statuses([404] * 5)]
    run = await ingest(gw=14)
    assert (run.status, run.gameweek, run.request_count) == (RunStatus.failed, 14, 5)
    assert fpl.paths == [picks_path(row, 14) for row in SMALL[1:]]  # no standings request
    assert run.failed_entry_ids == [row["entry"] for row in SMALL[1:]]
    assert (await dumped(db, LeagueEntry), await dumped(db, Manager)) == before


async def test_an_earlier_gameweek_is_completed_from_its_stored_standings(
    db: AsyncSession, a_week_later: None, ingest: Ingest, fpl: FakeFpl, redis: Redis
) -> None:
    await seed_standings(db, G, SMALL)
    before = await dumped(db, LeagueEntry), await dumped(db, Manager)
    run = await ingest()
    assert (run.status, run.failed_entry_ids) == (RunStatus.complete, [])
    assert fpl.paths == [picks_path(row) for row in SMALL[1:]]
    assert await owners(db) == {row["entry"] for row in SMALL}
    assert (await dumped(db, LeagueEntry), await dumped(db, Manager)) == before
    metrics = await read_snapshot(redis, LEAGUE, G)
    assert metrics is not None and metrics.n_entries == 6


async def test_an_earlier_gameweek_without_standings_is_refused(
    db: AsyncSession, a_week_later: None, ingest: Ingest, fpl: FakeFpl
) -> None:
    await seed_standings(db, G, SMALL)  # those of another gameweek do not help
    with pytest.raises(StandingsNotStored, match="no standings stored for GW14; standings cannot"):
        await ingest(gw=14)
    assert fpl.requests == []
    assert await league_runs(db) == []
    assert await count(db, LeagueEntry) == 6


async def test_the_current_gameweek_takes_its_standings_from_fpl(
    db: AsyncSession, a_week_later: None, ingest: Ingest, fpl: FakeFpl
) -> None:
    await seed_standings(db, G, SMALL)
    fpl.queue = [standings([MINE])]
    assert (await ingest(gw=G + 1)).status == RunStatus.complete
    assert fpl.paths == [f"leagues-classic/{LEAGUE}/standings/?page_standings=1"]
    assert await count(db, LeagueEntry) == 6 + 1


# --- Failures ---


async def test_one_entry_that_fails_leaves_the_league_partial(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, redis: Redis
) -> None:
    fpl.queue = [standings(SMALL), *statuses(UNAVAILABLE)]
    run = await ingest()
    failed = SMALL[1]["entry"]
    assert (run.status, run.failed_entry_ids) == (RunStatus.partial, [failed])
    assert run.request_count == 1 + 4 + 4
    assert await owners(db) == {row["entry"] for row in SMALL} - {failed}
    metrics = await read_snapshot(redis, LEAGUE, G)
    assert metrics is not None
    assert (metrics.status, metrics.missing_entry_ids) == ("partial", [failed])

    # The next run asks for the missing one only.
    fpl.requests.clear()
    fpl.queue = [standings(SMALL)]
    assert (await ingest()).status == RunStatus.complete
    assert fpl.paths[1:] == [picks_path(SMALL[1])]


async def test_a_short_rate_limit_is_waited_out(
    ingest: Ingest, fpl: FakeFpl, clock: FakeClock
) -> None:
    clock.sleeps.clear()
    limited = httpx.Response(429, headers={"Retry-After": "7"})
    fpl.queue = [standings(SMALL), limited]
    run = await ingest()
    assert (run.status, run.request_count) == (RunStatus.complete, 1 + 1 + 5)
    assert 7 in clock.sleeps


@pytest.mark.parametrize("failure", [UNAVAILABLE, LIMITED], ids=["down", "rate limited"])
async def test_three_failures_in_a_row_stop_the_run(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, failure: list[int]
) -> None:
    fpl.queue = [standings(SMALL), ok(picks_of(SMALL[1]["entry"])), *statuses(failure * 3)]
    run = await ingest()
    assert run.status == RunStatus.partial
    assert run.failed_entry_ids == [row["entry"] for row in SMALL[2:]]  # the last was never asked
    assert run.request_count == 1 + 1 + 3 * len(failure)
    assert await owners(db) == {ME, SMALL[1]["entry"]}


async def test_a_success_in_between_starts_the_count_again(ingest: Ingest, fpl: FakeFpl) -> None:
    good = ok(picks_of(SMALL[3]["entry"]))
    fpl.queue = [standings(SMALL), *statuses(UNAVAILABLE * 2), good, *statuses(UNAVAILABLE * 2)]
    run = await ingest()
    assert run.request_count == 1 + 4 * 4 + 1


async def test_entries_without_picks_do_not_stop_the_run(
    ingest: Ingest, fpl: FakeFpl, caplog: pytest.LogCaptureFixture
) -> None:
    fpl.queue = [standings(SMALL), *statuses([404] * 4)]
    run = await ingest()
    assert (run.status, run.request_count) == (RunStatus.partial, 6)
    assert run.failed_entry_ids == [row["entry"] for row in SMALL[1:5]]
    assert "no_picks" in caplog.text


async def test_when_every_rival_fails_the_run_fails(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings(SMALL), *statuses([404] * 5)]
    run = await ingest()
    assert run.status == RunStatus.failed
    assert run.error is not None and "no picks" in run.error
    assert run.failed_entry_ids == [row["entry"] for row in SMALL[1:]]
    assert await count(db, LeagueEntry) == 6  # the standings are kept
    assert (await league_runs(db)) == [run]


async def test_standings_that_fail_leave_no_half_league(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings(RESULTS[:50], has_next=True), *statuses(UNAVAILABLE)]
    run = await ingest()
    assert run.status == RunStatus.failed
    assert run.error is not None and "page_standings=2" in run.error
    assert run.failed_entry_ids == []
    assert await count(db, LeagueEntry) == 0


@pytest.mark.parametrize("repeated", [SMALL, []], ids=["same entries", "no entries"])
async def test_standings_that_never_end_fail_the_run(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, repeated: list[dict[str, Any]]
) -> None:
    more = [standings(repeated, page=page, has_next=True) for page in range(2, 6)]
    fpl.queue = [standings(SMALL, has_next=True), *more]
    run = await ingest()
    assert (run.status, run.request_count) == (RunStatus.failed, 2)
    assert run.error is not None and "page_standings=2" in run.error
    assert await count(db, LeagueEntry) == 0
    assert await count(db, Manager) == 1


async def test_a_squad_with_an_unknown_player_is_a_failed_entry(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, caplog: pytest.LogCaptureFixture
) -> None:
    mine = {pick["element"] for pick in json.loads(recorded("picks_1_gw15.json"))["picks"]}
    others = [{pick["element"] for pick in picks_of(row["entry"])["picks"]} for row in SMALL[2:]]
    signing = min(
        {pick["element"] for pick in picks_of(SMALL[1]["entry"])["picks"]}.difference(mine, *others)
    )
    for snapshot in await stored(db, PlayerGameweekSnapshot):
        if snapshot.player_id == signing:
            await db.delete(snapshot)
    await db.flush()
    await db.delete(await db.get_one(Player, signing))
    await db.commit()
    fpl.queue = [standings(SMALL)]
    run = await ingest()
    assert (run.status, run.failed_entry_ids) == (RunStatus.partial, [SMALL[1]["entry"]])
    assert "refresh-reference" in caplog.text


async def test_an_interrupted_run_keeps_what_it_stored_and_its_snapshots_agree(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl, redis: Redis
) -> None:
    fpl.queue = [standings(SMALL), ok(picks_of(SMALL[1]["entry"])), RuntimeError("bug")]
    with pytest.raises(RuntimeError):
        await ingest()
    [run] = await league_runs(db)
    assert (run.status, run.error) == (RunStatus.failed, "unexpected RuntimeError")
    metrics = await read_snapshot(redis, LEAGUE, G)
    assert metrics is not None and metrics.n_entries == 2


async def test_redis_being_down_does_not_change_the_run(
    db: AsyncSession, ready: None, client: FplClient, clock: FakeClock, fpl: FakeFpl
) -> None:
    refused = Redis.from_url("redis://127.0.0.1:1/0")
    fpl.queue = [standings(SMALL)]
    run = await ingest_league(
        db, client, refused, LEAGUE, G, size_cap=CAP, force=True, now=clock.utc_now
    )
    await refused.aclose()
    assert run.status == RunStatus.complete


# --- Several leagues ---

FIRST, SECOND, THIRD = 5515, 1757, 5519  # of 6, 8 and 8 entries


@pytest.fixture
def ingest_all(
    ready: None, db: AsyncSession, client: FplClient, redis: Redis, clock: FakeClock
) -> Ingest:
    async def run(*ids: int, **options: Any) -> list[IngestionRun]:
        leagues = [await db.get_one(MiniLeague, league) for league in ids]
        options = {"size_cap": CAP, "force": True, "now": clock.utc_now, **options}
        return (await ingest_leagues(db, client, redis, leagues, G, **options)).runs

    return run


async def test_leagues_go_by_size_then_id_and_skipped_ones_are_left_out(
    ingest_all: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings([MINE], league=league) for league in (FIRST, SECOND, THIRD)]
    runs = await ingest_all(THIRD, 314, SECOND, 1524, FIRST)
    assert [run.target_id for run in runs] == [FIRST, SECOND, THIRD]
    assert len(fpl.requests) == 3


async def test_a_shared_rival_is_fetched_once(
    db: AsyncSession, ingest_all: Ingest, fpl: FakeFpl
) -> None:
    good = [ok(picks_of(row["entry"])) for row in SMALL]
    fpl.queue = [standings(SMALL[:4], league=FIRST), *good[1:4], standings(SMALL, league=SECOND)]
    runs = await ingest_all(FIRST, SECOND)
    assert [run.request_count for run in runs] == [1 + 3, 1 + 2]
    assert len(set(fpl.paths)) == len(fpl.paths)
    assert await count(db, LeagueEntry) == 4 + 6


async def test_an_entry_that_failed_is_not_tried_again_in_the_same_pass(
    ingest_all: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [
        standings(SMALL[:3], league=FIRST),
        *statuses(UNAVAILABLE),
        ok(picks_of(SMALL[2]["entry"])),
        standings(SMALL[:4], league=SECOND),
    ]
    first, second = await ingest_all(FIRST, SECOND)
    failed = [SMALL[1]["entry"]]
    assert (first.status, first.failed_entry_ids) == (RunStatus.partial, failed)
    assert (second.status, second.failed_entry_ids) == (RunStatus.partial, failed)
    assert second.request_count == 1 + 1


async def test_a_rival_stored_later_completes_the_snapshot_of_an_earlier_league(
    ingest_all: Ingest, fpl: FakeFpl, redis: Redis
) -> None:
    fpl.queue = [standings(SMALL[:3], league=FIRST), *statuses(UNAVAILABLE)]
    await ingest_all(FIRST)
    before = await read_snapshot(redis, FIRST, G)
    assert before is not None and before.status == "partial"
    fpl.queue = [standings(SMALL[:2], league=SECOND)]
    await ingest_all(SECOND)
    after = await read_snapshot(redis, FIRST, G)
    assert after is not None and (after.status, after.n_entries) == ("complete", 3)


# --- The command line ---


@pytest.fixture
def command(ready: None, command: Callable[..., Any]) -> Callable[..., Any]:
    return command


async def test_the_command_ingests_one_league(
    db: AsyncSession,
    command: Callable[..., Any],
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fpl.queue = [ok(ENTRY), standings(SMALL, league=FIRST)]
    assert await command(["ingest-leagues", "--league", str(FIRST), "--gw", "15", "--force"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "5 squads restored to their deadline lineup",
        f"league {FIRST} run for gameweek 15: complete, 6 FPL requests",
    ]
    assert len(fpl.requests) == 7
    assert [run.target_id for run in await league_runs(db)] == [FIRST]


async def test_the_help_says_what_force_stores(
    command: Callable[..., Any], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        await command(["ingest-leagues", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "undo FPL's automatic substitutions" in text
    assert "the lineup set at the deadline is stored" in text


async def test_the_command_lists_skipped_leagues_with_the_reason(
    command: Callable[..., Any], fpl: FakeFpl, capsys: pytest.CaptureFixture[str]
) -> None:
    keep = {FIRST, 314, 1524}
    classic = [league for league in ENTRY["leagues"]["classic"] if league["id"] in keep]
    fpl.queue = [ok({**ENTRY, "leagues": {"classic": classic}}), standings([MINE], league=FIRST)]
    assert await command(["ingest-leagues"]) == 0  # the current gameweek
    lines = capsys.readouterr().out.splitlines()
    assert "league 314: skipped — public league" in lines
    assert "league 1524: skipped — 1007 entries exceeds the cap of 100" in lines
    assert f"league {FIRST} run for gameweek 15: complete, 1 FPL requests" in lines


async def test_a_league_i_have_left_is_kept_and_no_longer_ingested(
    db: AsyncSession,
    command: Callable[..., Any],
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    classic = [league for league in ENTRY["leagues"]["classic"] if league["id"] == FIRST]
    left = {**ENTRY, "leagues": {"classic": classic}}
    leagues = await count(db, MiniLeague)
    fpl.queue = [ok(left), standings([MINE], league=FIRST)]
    assert await command(["ingest-leagues"]) == 0
    assert [run.target_id for run in await league_runs(db)] == [FIRST]
    assert await count(db, MiniLeague) == leagues

    fpl.queue = [ok(left)]
    assert await command(["ingest-leagues", "--league", str(SECOND)]) == 1
    assert f"league {SECOND}" in capsys.readouterr().err


async def test_a_partial_league_exits_1_and_says_how_many_are_missing(
    command: Callable[..., Any], fpl: FakeFpl, capsys: pytest.CaptureFixture[str]
) -> None:
    fpl.queue = [ok(ENTRY), standings(SMALL, league=FIRST), httpx.Response(404)]
    assert await command(["ingest-leagues", "--league", str(FIRST), "--force"]) == 1
    printed = capsys.readouterr()
    assert "partial, 6 FPL requests" in printed.out
    assert "1 of its entries" in printed.err


async def test_the_command_needs_my_squad_first(
    db: AsyncSession,
    command: Callable[..., Any],
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (await db.get_one(Manager, ME)).is_me = False
    await db.commit()
    assert await command(["ingest-leagues"]) == 1
    assert "refresh-entry" in capsys.readouterr().err
    assert fpl.requests == []


@pytest.mark.parametrize("gameweek", [G + 1, 99, 0])
async def test_a_gameweek_that_is_not_live_is_explained(
    db: AsyncSession,
    command: Callable[..., Any],
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
    gameweek: int,
) -> None:
    tables = (MiniLeague, IngestionRun, LeagueEntry, Manager, GameweekPick)
    before = [await dumped(db, table) for table in tables]
    fpl.queue = [ok({**ENTRY, "leagues": {"classic": []}})]
    assert await command(["ingest-leagues", "--gw", str(gameweek)]) == 1
    printed = capsys.readouterr()
    assert (printed.out, printed.err) == ("", f"gameweek {gameweek} is not live\n")
    assert fpl.requests == []
    assert [await dumped(db, table) for table in tables] == before


async def test_an_earlier_gameweek_without_standings_is_explained(
    db: AsyncSession,
    a_week_later: None,
    command: Callable[..., Any],
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await seed_standings(db, G, SMALL)
    leagues = await dumped(db, MiniLeague)
    # None of any league, and none of the league asked for.
    for options in (["--gw", "14"], ["--gw", "15", "--league", str(FIRST)]):
        assert await command(["ingest-leagues", *options]) == 1
        printed = capsys.readouterr()
        assert printed.out == ""
        assert f"no standings stored for GW{options[1]}" in printed.err
    assert fpl.requests == []
    assert await league_runs(db) == []
    assert await dumped(db, MiniLeague) == leagues


async def test_a_league_without_the_earlier_standings_does_not_stop_the_others(
    db: AsyncSession,
    a_week_later: None,
    command: Callable[..., Any],
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await seed_standings(db, G, [MINE])
    keep = {FIRST, LEAGUE}
    classic = [league for league in ENTRY["leagues"]["classic"] if league["id"] in keep]
    fpl.queue = [ok({**ENTRY, "leagues": {"classic": classic}})]
    assert await command(["ingest-leagues", "--gw", "15"]) == 1
    printed = capsys.readouterr()
    assert f"league {LEAGUE} run for gameweek 15: complete, 0 FPL requests" in printed.out
    assert f"league {FIRST}: no standings stored for GW15" in printed.err
    assert [run.target_id for run in await league_runs(db)] == [LEAGUE]
    assert fpl.paths == ["entry/1/"]


# --- What the API says about a run that stored no standings ---


@pytest.mark.parametrize("cause", ["grown", "empty"])
async def test_a_complete_run_without_standings_is_not_an_analysis(
    environment: pytest.MonkeyPatch,
    db: AsyncSession,
    client: FplClient,
    clock: FakeClock,
    ingest: Ingest,
    fpl: FakeFpl,
    cause: str,
) -> None:
    async def listed(path: str) -> dict[str, Any]:
        body = (await get(path)).json()
        leagues = body["leagues"] if path == "/leagues" else body["leagues"]["leagues"]
        return next(league for league in leagues if league["league_id"] == LEAGUE)

    fpl.queue = [standings(RESULTS[:50], has_next=True)] if cause == "grown" else [standings([])]
    run = await ingest(size_cap=49 if cause == "grown" else CAP)
    assert run.status == RunStatus.complete
    await discover_leagues(db, client, ME, size_cap=CAP, now=clock.utc_now())
    await db.commit()

    league = await listed("/leagues")
    assert (league["eligibility"], league["analysed"]) == ("eligible", False)
    assert (league["last_run"]["status"], league["ingested_gameweek"]) == ("complete", None)
    for number in ("metrics_status", "n_entries", "expected_entries", "my_rank", "my_total"):
        assert league[number] is None
    assert (await listed("/me"))["analysed"] is False

    # Once there are standings it counts, in both.
    fpl.queue = [standings(SMALL)]
    assert (await ingest()).status == RunStatus.complete
    assert (await listed("/leagues"))["n_entries"] == 6
    assert (await listed("/me"))["analysed"] is True
