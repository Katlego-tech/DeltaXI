"""The squad a rival has back after a Free Hit, fetched by a league run.

Constructed: nobody in the recorded league played Free Hit, so the chip is added to recorded
squads, and the recorded squad of gameweek 15 stands in for those of the gameweeks before it.
"""

import json
from typing import Any

import httpx
import pytest
from fake_fpl import FakeFpl, ok, recorded
from ingest_rows import stored
from redis.asyncio import Redis
from sqlmodel.ext.asyncio.session import AsyncSession
from test_ingest_leagues import (
    FIRST,
    LEAGUE,
    MINE,
    SECOND,
    SUBSTITUTED,
    UNAVAILABLE,
    Ingest,
    a_week_later,  # noqa: F401  (a fixture)
    picks_of,
    picks_path,
    rows_of,
    seed_standings,
    standings,
    statuses,
    two_captains,
    with_picks,
)
from test_ingest_leagues import G as G
from test_ingest_leagues import ingest as ingest  # fixtures
from test_ingest_leagues import ingest_all as ingest_all
from test_ingest_leagues import ready as ready
from test_ingest_leagues import unfinished as unfinished

from app.fpl_client import EntryPicksResponse
from app.ingest.lineup import deadline_lineup
from app.metrics import league_metrics
from app.models import (
    GameweekPick,
    LeagueEntry,
    ManagerGameweek,
    Player,
    Position,
    RunStatus,
)
from app.snapshots import read_picks, read_snapshot

ROW, OTHER = SUBSTITUTED[:2]
RIVAL = ROW["entry"]
STANDINGS = f"leagues-classic/{LEAGUE}/standings/?page_standings=1"
POSITIONS = {
    row["id"]: Position(row["element_type"])
    for row in json.loads(recorded("bootstrap-static.json"))["elements"]
}


def played(
    row: dict[str, Any], gameweek: int = G, chip: str | None = "freehit", *, now: bool = False
) -> httpx.Response:
    """The squad of `row` in `gameweek`, after FPL's substitutions unless it is of `now`."""
    sent = {**picks_of(row["entry"]), "active_chip": chip}
    sent["entry_history"] = {**sent["entry_history"], "event": gameweek}
    if now:
        lineup = deadline_lineup(EntryPicksResponse.model_validate(sent), POSITIONS)
        sent |= {"picks": [pick.model_dump() for pick in lineup], "automatic_subs": []}
    return ok(sent)


async def squad_in(db: AsyncSession, gameweek: int) -> set[tuple[int, int, int, bool, bool]]:
    return {
        (p.element_id, p.position, p.multiplier, p.is_captain, p.is_vice_captain)
        for p in await stored(db, GameweekPick)
        if (p.manager_id, p.gameweek) == (RIVAL, gameweek)
    }


async def gameweeks_of(db: AsyncSession, entry: int = RIVAL) -> dict[int, str | None]:
    """The chip of each gameweek whose squad is stored."""
    with_picks = {(p.manager_id, p.gameweek) for p in await stored(db, GameweekPick)}
    rows = {
        (r.manager_id, r.gameweek): r.active_chip
        for r in await stored(db, ManagerGameweek)
        if r.manager_id == entry
    }
    assert rows.keys() == {key for key in with_picks if key[0] == entry}
    return {gameweek: chip for (_, gameweek), chip in rows.items()}


async def test_the_deadline_lineup_before_the_free_hit_is_stored(
    db: AsyncSession, unfinished: None, ingest: Ingest, fpl: FakeFpl, redis: Redis
) -> None:
    now = [played(ROW, now=True), played(OTHER, chip=None, now=True)]
    fpl.queue = [standings([MINE, ROW, OTHER]), *now, played(ROW, G - 1, None)]
    run = await ingest(force=False)
    assert (run.status, run.failed_entry_ids, run.request_count) == (RunStatus.complete, [], 4)
    assert fpl.paths == [STANDINGS, picks_path(ROW), picks_path(OTHER), picks_path(ROW, G - 1)]

    assert await gameweeks_of(db) == {G: "freehit", G - 1: None}
    sent = EntryPicksResponse.model_validate(picks_of(RIVAL))
    assert sent.automatic_subs != []
    positions = {player.id: player.position for player in await stored(db, Player)}
    assert await squad_in(db, G - 1) == rows_of(deadline_lineup(sent, positions))
    assert {entry.gameweek for entry in await stored(db, LeagueEntry)} == {G}

    # The league's own numbers are the record of G.
    metrics = await read_snapshot(redis, LEAGUE, G)
    assert metrics is not None
    ids = [row["entry"] for row in (MINE, ROW, OTHER)]
    picks = await read_picks(db, G, ids)
    assert metrics == league_metrics(LEAGUE, G, picks, MINE["entry"], ids, metrics.computed_at)
    assert await read_snapshot(redis, LEAGUE, G - 1) is None

    fpl.requests.clear()
    fpl.queue = [standings([MINE, ROW, OTHER])]
    assert (await ingest(force=False)).request_count == 1


async def test_two_free_hits_in_a_row_are_walked_past_two_requests_at_a_time(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    league = standings([MINE, ROW])
    fpl.queue = [league, played(ROW), played(ROW, G - 1), played(ROW, G - 2)]
    assert (await ingest()).request_count == 4
    assert fpl.paths[2:] == [picks_path(ROW, G - 1), picks_path(ROW, G - 2)]

    fpl.requests.clear()
    fpl.queue = [league, played(ROW, G - 3, "wildcard")]
    assert (await ingest()).request_count == 2
    assert await gameweeks_of(db) == {
        G: "freehit",
        G - 1: "freehit",
        G - 2: "freehit",
        G - 3: "wildcard",
    }


async def test_a_shared_rival_is_asked_for_the_earlier_squad_once(
    ingest_all: Ingest, fpl: FakeFpl
) -> None:
    rows = [MINE, ROW]
    fpl.queue = [standings(rows, league=FIRST), played(ROW), played(ROW, G - 1, None)]
    fpl.queue.append(standings(rows, league=SECOND))
    assert [run.request_count for run in await ingest_all(FIRST, SECOND)] == [3, 1]


@pytest.mark.parametrize("answer", ["no squad", "impossible"])
async def test_a_shared_rival_whose_earlier_squad_fails_is_asked_for_it_once(
    ingest_all: Ingest, fpl: FakeFpl, answer: str
) -> None:
    refusal = httpx.Response(404) if answer == "no squad" else impossible()
    fpl.queue = [standings([MINE, ROW], league=FIRST), played(ROW), refusal]
    fpl.queue += [standings([MINE, ROW, OTHER], league=SECOND), played(OTHER)]
    fpl.queue.append(played(OTHER, G - 1, None))  # another rival is still asked for
    runs = await ingest_all(FIRST, SECOND)
    assert [(run.status, run.request_count) for run in runs] == [
        (RunStatus.complete, 3),
        (RunStatus.complete, 3),
    ]
    assert fpl.paths.count(picks_path(ROW, G - 1)) == 1


async def test_after_an_outage_no_later_league_asks_for_an_earlier_squad(
    ingest_all: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings([MINE, ROW], league=FIRST), played(ROW), *statuses(UNAVAILABLE)]
    fpl.queue += [standings([MINE, ROW, OTHER], league=SECOND), played(OTHER)]
    runs = await ingest_all(FIRST, SECOND)
    assert [run.status for run in runs] == [RunStatus.complete] * 2
    assert set(fpl.paths) & {picks_path(ROW, G - 1), picks_path(OTHER, G - 1)} == {
        picks_path(ROW, G - 1)
    }


async def test_after_three_failures_in_a_row_no_later_league_asks_for_one_either(
    ingest_all: Ingest, fpl: FakeFpl
) -> None:
    down = SUBSTITUTED[2:5]
    fpl.queue = [standings([MINE, *down], league=FIRST), *statuses(UNAVAILABLE * 3)]
    fpl.queue += [standings([MINE, ROW, OTHER, *down], league=SECOND), played(ROW), played(OTHER)]
    assert [run.status for run in await ingest_all(FIRST, SECOND)] == [
        RunStatus.failed,
        RunStatus.partial,
    ]
    assert picks_path(ROW, G - 1) not in fpl.paths


def impossible() -> httpx.Response:
    sent = json.loads(with_picks(RIVAL, two_captains).content)
    return ok({**sent, "entry_history": {**sent["entry_history"], "event": G - 1}})


@pytest.mark.parametrize(
    ("answers", "reason", "goes_on"),
    [
        pytest.param(statuses([404]), "no_picks", True, id="no squad"),
        pytest.param([impossible()], "do not match", True, id="an impossible squad"),
        pytest.param(statuses(UNAVAILABLE), "503", False, id="an outage"),
        pytest.param(
            [played(ROW, G - 2, None)], "gameweek 13 instead of 14", False, id="another gameweek"
        ),
    ],
)
async def test_an_earlier_squad_that_cannot_be_read_leaves_the_league_complete(
    db: AsyncSession,
    ingest: Ingest,
    fpl: FakeFpl,
    caplog: pytest.LogCaptureFixture,
    answers: list[httpx.Response],
    reason: str,
    goes_on: bool,
) -> None:
    fpl.queue = [standings([MINE, ROW, OTHER]), played(ROW), played(OTHER), *answers]
    if goes_on:
        fpl.queue.append(played(OTHER, G - 1, None))
    run = await ingest()
    assert (run.status, run.error, run.failed_entry_ids) == (RunStatus.complete, None, [])
    assert run.request_count == 3 + len(answers) + goes_on
    assert (picks_path(OTHER, G - 1) in fpl.paths) == goes_on
    assert await gameweeks_of(db) == {G: "freehit"}
    [said] = [r.getMessage() for r in caplog.records if "earlier_squad" in r.getMessage()]
    assert str(RIVAL) in said and reason in said


async def test_after_three_failures_in_a_row_no_earlier_squad_is_asked_for(
    ingest: Ingest, fpl: FakeFpl
) -> None:
    down = SUBSTITUTED[2:5]
    fpl.queue = [standings([MINE, ROW, *down]), played(ROW), *statuses(UNAVAILABLE * 3)]
    run = await ingest()
    assert (run.status, run.request_count) == (RunStatus.partial, 2 + 12)


async def test_a_run_for_an_earlier_gameweek_asks_for_nothing_more(
    db: AsyncSession,
    a_week_later: None,  # noqa: F811
    ingest: Ingest,
    fpl: FakeFpl,
) -> None:
    await seed_standings(db, G, [MINE, ROW])
    fpl.queue = [played(ROW)]
    assert (await ingest()).status == RunStatus.complete
    assert fpl.paths == [picks_path(ROW)]


async def test_the_squad_of_another_gameweek_is_never_stored_as_this_one(
    db: AsyncSession, ingest: Ingest, fpl: FakeFpl
) -> None:
    fpl.queue = [standings([MINE, ROW, OTHER]), played(ROW, G - 1, None), played(OTHER, chip=None)]
    run = await ingest()
    assert (run.status, run.failed_entry_ids) == (RunStatus.partial, [RIVAL])
    assert await gameweeks_of(db) == {}
