"""The reference refresh and the run states, over the recorded bootstrap and fixtures."""

import asyncio
import itertools
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fake_fpl import FETCHED_AT, RESPONSE_SECONDS, FakeClock, FakeFpl, ok, recorded
from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import TtlCache
from app.fpl_client import FplClient
from app.ingest import RunInProgress
from app.ingest.reference import refresh_reference
from app.ingest.runs import IllegalTransition, create_run, move_run
from app.models import (
    ChipWindow,
    Fixture,
    Gameweek,
    IngestionRun,
    Player,
    PlayerGameweekSnapshot,
    RunKind,
    RunStatus,
    Team,
)

BOOTSTRAP: dict[str, Any] = json.loads(recorded("bootstrap-static.json"))
FIXTURES: list[dict[str, Any]] = json.loads(recorded("fixtures.json"))
REFERENCE_TABLES: list[type[SQLModel]] = [
    Team,
    Gameweek,
    ChipWindow,
    Player,
    Fixture,
    PlayerGameweekSnapshot,
]
COUNTS = {
    "Team": len(BOOTSTRAP["teams"]),
    "Gameweek": len(BOOTSTRAP["events"]),
    "ChipWindow": len(BOOTSTRAP["chips"]),
    "Player": len(BOOTSTRAP["elements"]),
    "Fixture": len(FIXTURES),
    "PlayerGameweekSnapshot": len(BOOTSTRAP["elements"]),
}
NOTHING = dict.fromkeys(COUNTS, 0)
TWELVE_HOURS = 43_200
BOTH = ["bootstrap-static/", "fixtures/"]

type Refresh = Callable[..., Any]


@pytest.fixture
def refresh(db: AsyncSession, client: FplClient, redis: Redis, clock: FakeClock) -> Refresh:
    cache = TtlCache(redis, monotonic=clock.monotonic)

    async def run(*, force: bool = False) -> IngestionRun:
        return await refresh_reference(db, client, cache, force=force, now=clock.utc_now)

    return run


async def counts(db: AsyncSession) -> dict[str, int]:
    return {
        table.__name__: (await db.exec(select(func.count()).select_from(table))).one()
        for table in REFERENCE_TABLES
    }


async def stored[Row: SQLModel](db: AsyncSession, table: type[Row]) -> list[Row]:
    """Every row, read again from the database."""
    again = {"populate_existing": True}
    return list((await db.exec(select(table), execution_options=again)).all())


def when(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


async def snapshots_by_key(db: AsyncSession) -> dict[tuple[int, int], dict[str, Any]]:
    rows = await stored(db, PlayerGameweekSnapshot)
    return {(row.player_id, row.gameweek): row.model_dump() for row in rows}


def edited_bootstrap(**element: Any) -> httpx.Response:
    """The recorded bootstrap with the first player changed."""
    first, *others = BOOTSTRAP["elements"]
    return ok({**BOOTSTRAP, "elements": [{**first, **element}, *others]})


# --- What is stored ---


async def test_everything_recorded_is_stored(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    run = await refresh()
    assert fpl.paths == BOTH
    assert await counts(db) == COUNTS

    (row,) = await stored(db, IngestionRun)
    assert row == run
    assert (row.kind, row.target_id, row.gameweek) == (RunKind.reference, None, 16)
    assert (row.status, row.request_count) == (RunStatus.complete, 2)
    assert (row.error, row.failed_entry_ids) == (None, [])
    assert row.started_at == FETCHED_AT
    assert row.finished_at is not None and row.finished_at > row.started_at


async def test_players_and_their_snapshots_hold_what_fpl_sent(
    db: AsyncSession, refresh: Refresh, clock: FakeClock
) -> None:
    await refresh()
    players = {player.id: player for player in await stored(db, Player)}
    snapshots = {row.player_id: row for row in await stored(db, PlayerGameweekSnapshot)}
    fetched_at = snapshots[1].captured_at
    assert FETCHED_AT < fetched_at < clock.utc_now()
    for sent in BOOTSTRAP["elements"]:
        assert players[sent["id"]].model_dump() == {
            "id": sent["id"],
            "web_name": sent["web_name"],
            "first_name": sent["first_name"],
            "second_name": sent["second_name"],
            "team_id": sent["team"],
            "position": sent["element_type"],
            "removed": sent["removed"],
            "updated_at": fetched_at,
        }
        copied = (
            "now_cost",
            "cost_change_event",
            "cost_change_start",
            "total_points",
            "minutes",
            "status",
            "chance_of_playing_next_round",
            "news",
            "transfers_in_event",
            "transfers_out_event",
        )
        decimals = ("form", "selected_by_percent", "ep_next", "points_per_game")
        assert snapshots[sent["id"]].model_dump() == {
            "player_id": sent["id"],
            "gameweek": 17,  # the run-up to the next deadline
            **{name: sent[name] for name in copied},
            **{name: Decimal(sent[name]) for name in decimals},
            "news_added": when(sent["news_added"]),
            "captured_at": fetched_at,
        }


async def test_teams_gameweeks_chips_and_fixtures_hold_what_fpl_sent(
    db: AsyncSession, refresh: Refresh, clock: FakeClock
) -> None:
    await refresh()
    teams = {row.id: row for row in await stored(db, Team)}
    for sent in BOOTSTRAP["teams"]:
        row = teams[sent["id"]]
        assert (row.name, row.short_name) == (sent["name"], sent["short_name"])
        assert row.strength is None
    gameweeks = {row.id: row for row in await stored(db, Gameweek)}
    for sent in BOOTSTRAP["events"]:
        flags = ("name", "is_previous", "is_current", "is_next", "finished", "data_checked")
        row = gameweeks[sent["id"]]
        assert row.model_dump(include=set(flags)) == {name: sent[name] for name in flags}
        assert row.deadline_time == when(sent["deadline_time"])
    chips = {row.id: row for row in await stored(db, ChipWindow)}
    for sent in BOOTSTRAP["chips"]:
        assert chips[sent["id"]].model_dump() == {
            name: sent[name] for name in ("id", "name", "number", "start_event", "stop_event")
        }
    fixtures = {row.id: row for row in await stored(db, Fixture)}
    for sent in FIXTURES:
        assert fixtures[sent["id"]].model_dump() == {
            "id": sent["id"],
            "gameweek": sent["event"],
            "kickoff_time": when(sent["kickoff_time"]),
            "team_h_id": sent["team_h"],
            "team_a_id": sent["team_a"],
            "team_h_difficulty": sent["team_h_difficulty"],
            "team_a_difficulty": sent["team_a_difficulty"],
            "started": sent["started"],
            "finished": sent["finished"],
            "team_h_score": sent["team_h_score"],
            "team_a_score": sent["team_a_score"],
            "updated_at": clock.utc_now(),
        }


@pytest.mark.parametrize(
    ("fetched_at", "current", "described"),
    [
        (datetime(2026, 8, 1, tzinfo=UTC), None, 1),  # before the season's first deadline
        (datetime(2026, 12, 26, 11, 0, tzinfo=UTC), 17, 18),  # exactly at a deadline
        (datetime(2027, 7, 1, tzinfo=UTC), 38, 38),  # after the last one
    ],
)
async def test_snapshots_describe_the_next_gameweek(
    db: AsyncSession,
    refresh: Refresh,
    clock: FakeClock,
    fetched_at: datetime,
    current: int | None,
    described: int,
) -> None:
    clock.now += (fetched_at - clock.utc_now()).total_seconds() - RESPONSE_SECONDS
    run = await refresh()
    assert (run.status, run.gameweek) == (RunStatus.complete, current)
    snapshots = await stored(db, PlayerGameweekSnapshot)
    assert {snapshot.captured_at for snapshot in snapshots} == {fetched_at}
    assert {snapshot.gameweek for snapshot in snapshots} == {described}


async def test_a_bootstrap_cached_before_a_deadline_is_not_filed_after_it(
    db: AsyncSession, refresh: Refresh, clock: FakeClock, fpl: FakeFpl
) -> None:
    deadline = datetime(2026, 12, 26, 11, 0, tzinfo=UTC)  # of gameweek 17
    clock.now += (deadline - clock.utc_now()).total_seconds() - 3600
    await refresh()
    before = await snapshots_by_key(db)
    assert {gameweek for _, gameweek in before} == {17}

    clock.now += 7200
    run = await refresh()
    assert fpl.paths == BOTH  # the second refresh used the cached copy
    assert (run.status, run.gameweek) == (RunStatus.complete, 17)
    assert await snapshots_by_key(db) == before


# --- Running it again ---


async def test_running_again_changes_no_row_counts(
    db: AsyncSession, refresh: Refresh, clock: FakeClock, fpl: FakeFpl
) -> None:
    await refresh()
    clock.now += 3600
    again = await refresh()
    assert (again.status, again.request_count) == (RunStatus.complete, 0)
    forced = await refresh(force=True)
    assert (forced.status, forced.request_count) == (RunStatus.complete, 2)
    assert fpl.paths == BOTH * 2
    assert await counts(db) == COUNTS
    assert len(await stored(db, IngestionRun)) == 3


async def test_a_second_fetch_updates_the_rows_in_place(
    db: AsyncSession, refresh: Refresh, clock: FakeClock, fpl: FakeFpl
) -> None:
    await refresh()
    first_fetch = clock.utc_now()
    clock.now += 3600
    first = BOOTSTRAP["elements"][0]
    fpl.queue = [edited_bootstrap(now_cost=first["now_cost"] + 1, removed=True)]
    await refresh(force=True)

    fixtures = await stored(db, Fixture)
    assert {row.updated_at for row in fixtures} == {clock.utc_now()}  # moved, values unchanged
    snapshot = await db.get_one(PlayerGameweekSnapshot, (first["id"], 17))
    assert snapshot.now_cost == first["now_cost"] + 1
    assert snapshot.captured_at > first_fetch
    assert (await db.get_one(Player, first["id"])).removed
    assert await counts(db) == COUNTS


async def test_a_player_fpl_no_longer_lists_is_kept(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    await refresh()
    fpl.queue = [ok({**BOOTSTRAP, "elements": BOOTSTRAP["elements"][1:]})]
    await refresh(force=True)
    assert await counts(db) == COUNTS


async def test_a_new_gameweek_gets_its_own_snapshots(
    db: AsyncSession, refresh: Refresh, clock: FakeClock
) -> None:
    await refresh()
    clock.now += timedelta(days=5).total_seconds()  # past the deadline of gameweek 17
    run = await refresh(force=True)
    assert run.gameweek == 17
    per_player = COUNTS["Player"]
    assert (await counts(db))["PlayerGameweekSnapshot"] == 2 * per_player


# --- When fixtures are fetched ---


async def test_both_are_fetched_again_after_12_hours(
    refresh: Refresh, clock: FakeClock, fpl: FakeFpl, redis: Redis
) -> None:
    await refresh()
    clock.now += TWELVE_HOURS
    await redis.flushdb()  # Redis keeps real time, so its copies are expired by hand
    await refresh()
    assert fpl.paths == BOTH * 2


async def test_fixtures_follow_a_bootstrap_that_something_else_fetched(
    refresh: Refresh, client: FplClient, fpl: FakeFpl
) -> None:
    await refresh()
    await client.get_bootstrap(force=True)
    await refresh()
    assert fpl.paths == [*BOTH, *BOTH]


async def test_fixtures_are_fetched_when_none_are_stored(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    await refresh()
    for row in await stored(db, Fixture):
        await db.delete(row)
    await db.commit()
    await refresh()  # both cached copies are still fresh
    assert fpl.paths == [*BOTH, "fixtures/"]
    assert await counts(db) == COUNTS


# --- Failure ---


async def test_fpl_down_writes_nothing(db: AsyncSession, refresh: Refresh, fpl: FakeFpl) -> None:
    # The bootstrap arrives and the fixtures never do.
    fpl.queue = [ok(BOOTSTRAP), *(httpx.Response(503) for _ in range(4))]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error is not None and "503" in run.error
    assert run.request_count == 5
    assert run.finished_at is not None
    assert await counts(db) == NOTHING

    # The bootstrap is cached by now. The next run still stores everything.
    assert (await refresh()).status == RunStatus.complete
    assert await counts(db) == COUNTS


async def test_a_failure_leaves_the_last_good_rows_alone(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    await refresh()
    before = await snapshots_by_key(db)
    fpl.queue = [edited_bootstrap(now_cost=1), httpx.Response(403)]
    assert (await refresh(force=True)).status == RunStatus.failed
    assert await snapshots_by_key(db) == before


@pytest.mark.parametrize("change", [{"status": "z"}, {"element_type": 9}])
async def test_a_value_the_model_does_not_know_fails_loudly(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl, change: dict[str, Any]
) -> None:
    fpl.queue = [edited_bootstrap(**change)]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error is not None and str(next(iter(change.values()))) in run.error
    assert await counts(db) == NOTHING


async def test_a_chip_the_model_does_not_know_fails_loudly(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    first, *others = BOOTSTRAP["chips"]
    fpl.queue = [ok({**BOOTSTRAP, "chips": [{**first, "name": "mystery"}, *others]})]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error is not None and "mystery" in run.error
    assert await counts(db) == NOTHING


async def test_an_unexpected_error_fails_the_run_and_is_raised(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    fpl.queue = [edited_bootstrap(team=99)]  # no such team: the database refuses it
    with pytest.raises(IntegrityError):
        await refresh()
    (run,) = await stored(db, IngestionRun)
    assert (run.status, run.error) == (RunStatus.failed, "unexpected IntegrityError")
    assert await counts(db) == NOTHING


async def test_a_cancelled_refresh_does_not_stay_running(
    db: AsyncSession, client: FplClient, redis: Redis, clock: FakeClock, fpl: FakeFpl
) -> None:
    task = asyncio.create_task(refresh_reference(db, client, TtlCache(redis), now=clock.utc_now))
    async with asyncio.timeout(5):
        await fpl.requested.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (run,) = await stored(db, IngestionRun)
    assert (run.status, run.error) == (RunStatus.failed, "interrupted")


@pytest.mark.parametrize("status", [RunStatus.pending, RunStatus.running])
async def test_a_second_run_at_the_same_time_is_refused(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl, status: RunStatus
) -> None:
    db.add(IngestionRun(kind=RunKind.reference, status=status, started_at=FETCHED_AT))
    await db.commit()
    with pytest.raises(RunInProgress):
        await refresh()
    assert fpl.requests == []
    assert len(await stored(db, IngestionRun)) == 1


async def test_a_run_for_another_target_is_no_obstacle(db: AsyncSession) -> None:
    for target_id in (1, 2):
        await create_run(db, RunKind.league, target_id=target_id, gameweek=16, now=FETCHED_AT)
    with pytest.raises(RunInProgress):
        await create_run(db, RunKind.league, target_id=1, gameweek=16, now=FETCHED_AT)


# --- The states of a run ---

DRAWN = {
    (RunStatus.pending, RunStatus.running),
    (RunStatus.pending, RunStatus.failed),
    (RunStatus.running, RunStatus.complete),
    (RunStatus.running, RunStatus.partial),
    (RunStatus.running, RunStatus.failed),
}


@pytest.mark.parametrize("kind", RunKind)
async def test_only_the_drawn_transitions_are_possible(db: AsyncSession, kind: RunKind) -> None:
    later = FETCHED_AT + timedelta(minutes=1)
    for before, after in itertools.product(RunStatus, RunStatus):
        run = IngestionRun(kind=kind, status=before, started_at=FETCHED_AT)
        db.add(run)
        await db.commit()
        allowed = (before, after) in DRAWN and (
            after != RunStatus.partial or kind == RunKind.league
        )
        if not allowed:
            with pytest.raises(IllegalTransition):
                await move_run(db, run, after, now=later)
            assert run.status == before
            await db.rollback()
            continue
        await move_run(db, run, after, now=later)
        await db.commit()
        if after == RunStatus.running:
            assert (run.started_at, run.finished_at) == (later, None)
        else:
            assert (run.started_at, run.finished_at) == (FETCHED_AT, later)


async def test_a_run_ended_by_another_process_stays_ended(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    async def end_it() -> None:
        (run,) = (await db.exec(select(IngestionRun))).all()
        await move_run(db, run, RunStatus.failed, now=FETCHED_AT, error="interrupted by restart")
        await db.commit()

    fpl.before_answer = end_it
    with pytest.raises(IllegalTransition):
        await refresh()
    (run,) = await stored(db, IngestionRun)
    assert (run.status, run.error) == (RunStatus.failed, "interrupted by restart")
    assert await counts(db) == NOTHING
