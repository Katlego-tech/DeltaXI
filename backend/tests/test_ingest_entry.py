"""The entry refresh over the recorded responses of one public entry."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fake_fpl import FETCHED_AT, FakeClock, FakeFpl, ok, recorded
from ingest_rows import stored, when
from redis.asyncio import Redis
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel import SQLModel, col, delete, func, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app import __main__ as cli
from app.cache import TtlCache
from app.db import create_engine
from app.fpl_client import FplClient
from app.ingest import UNKNOWN_ENTRY_ERROR, GameweekNotLive, RunInProgress
from app.ingest.entry import refresh_entry
from app.ingest.reference import refresh_reference
from app.models import (
    ChipPlay,
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    Manager,
    ManagerGameweek,
    ManagerTransfer,
    MiniLeague,
    Player,
    PlayerGameweekSnapshot,
    RunKind,
    RunStatus,
)
from app.report.facts import build_squad_facts

ME = 1
G = 16
CAP = 100
ENTRY: dict[str, Any] = json.loads(recorded("entry_1.json"))
HISTORY: dict[str, Any] = json.loads(recorded("entry_1_history.json"))
TRANSFERS: list[dict[str, Any]] = json.loads(recorded("entry_1_transfers.json"))
PICKS: dict[str, Any] = json.loads(recorded("picks_1_gw16.json"))
LEAGUES: list[dict[str, Any]] = ENTRY["leagues"]["classic"]
FIRST_RUN = ["entry/1/", "entry/1/history/", "entry/1/event/16/picks/", "entry/1/transfers/"]
RE_RUN = FIRST_RUN[:2]
ENTRY_TABLES: list[type[SQLModel]] = [
    Manager,
    ManagerGameweek,
    ChipPlay,
    GameweekPick,
    ManagerTransfer,
    MiniLeague,
]
COUNTS = {
    "Manager": 1,
    "ManagerGameweek": len(HISTORY["current"]),
    "ChipPlay": len(HISTORY["chips"]),
    "GameweekPick": 15,
    "ManagerTransfer": len(TRANSFERS),
    "MiniLeague": len(LEAGUES),
}
NOTHING = dict.fromkeys(COUNTS, 0)

# A recorded squad with two automatic substitutions: 346 for 112, and 334 for 356. The captain is
# 411, the vice-captain 480, and 251 is the substitute goalkeeper.
SUBSTITUTED: dict[str, Any] = json.loads(recorded("picks_25609_gw15.json"))
FIRST_SUB, SECOND_SUB = SUBSTITUTED["automatic_subs"]

type Refresh = Callable[..., Any]


@pytest.fixture
async def refresh(
    db: AsyncSession, client: FplClient, redis: Redis, clock: FakeClock, fpl: FakeFpl
) -> Refresh:
    """Refresh an entry, with the reference data stored and its requests forgotten."""
    cache = TtlCache(redis, monotonic=clock.monotonic)
    assert (await refresh_reference(db, client, cache, now=clock.utc_now)).status == "complete"
    fpl.requests.clear()

    async def run(entry_id: int = ME, *, earlier: timedelta = timedelta(0)) -> IngestionRun:
        return await refresh_entry(
            db, client, entry_id, size_cap=CAP, now=lambda: clock.utc_now() - earlier
        )

    return run


async def counts(db: AsyncSession) -> dict[str, int]:
    return {
        table.__name__: (await db.exec(select(func.count()).select_from(table))).one()
        for table in ENTRY_TABLES
    }


async def entry_runs(db: AsyncSession) -> list[IngestionRun]:
    return [run for run in await stored(db, IngestionRun) if run.kind == RunKind.entry]


# --- Load my squad ---


async def test_the_squad_is_stored_as_of_the_current_gameweek(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    run = await refresh()
    assert fpl.paths == FIRST_RUN  # never the next gameweek's picks
    assert await counts(db) == COUNTS

    (row,) = await entry_runs(db)
    assert row == run
    assert (row.target_id, row.gameweek) == (ME, G)
    assert (row.status, row.request_count, row.error) == (RunStatus.complete, 4, None)

    picks = {pick.element_id: pick.model_dump() for pick in await stored(db, GameweekPick)}
    assert picks == {
        sent["element"]: {
            "manager_id": ME,
            "gameweek": G,
            "element_id": sent["element"],
            "position": sent["position"],
            "multiplier": sent["multiplier"],
            "is_captain": sent["is_captain"],
            "is_vice_captain": sent["is_vice_captain"],
        }
        for sent in PICKS["picks"]
    }


async def test_manager_and_gameweeks(db: AsyncSession, refresh: Refresh, clock: FakeClock) -> None:
    await refresh()
    (manager,) = await stored(db, Manager)
    assert manager.model_dump(exclude={"updated_at"}) == {
        "id": ME,
        "entry_name": ENTRY["name"],
        "player_name": f"{ENTRY['player_first_name']} {ENTRY['player_last_name']}",
        "is_me": True,
        "started_event": ENTRY["started_event"],
    }
    assert FETCHED_AT < manager.updated_at <= clock.utc_now()

    chips = {chip["event"]: chip["name"] for chip in HISTORY["chips"]}
    rows = {row.gameweek: row for row in await stored(db, ManagerGameweek)}
    # For G the picks response is the source: here its total and rank differ from the history's.
    assert PICKS["entry_history"] != HISTORY["current"][-1]
    for sent in [*HISTORY["current"][:-1], PICKS["entry_history"]]:
        numbers = rows[sent["event"]].model_dump(exclude={"manager_id", "gameweek", "active_chip"})
        assert numbers == {name: sent[name] for name in numbers}
        assert rows[sent["event"]].active_chip == chips.get(sent["event"])
    assert rows[G].active_chip == PICKS["active_chip"]


async def test_chips_and_every_transfer(db: AsyncSession, refresh: Refresh) -> None:
    await refresh()
    plays = {(play.name, play.gameweek, play.played_at) for play in await stored(db, ChipPlay)}
    assert plays == {(c["name"], c["event"], when(c["time"])) for c in HISTORY["chips"]}

    names = ("event", "element_in", "element_in_cost", "element_out", "element_out_cost")
    assert {
        (
            row.time,
            row.gameweek,
            row.element_in_id,
            row.element_in_cost,
            row.element_out_id,
            row.element_out_cost,
        )
        for row in await stored(db, ManagerTransfer)
    } == {(when(sent["time"]), *(sent[name] for name in names)) for sent in TRANSFERS}


async def test_every_league_is_stored_with_its_eligibility(
    db: AsyncSession, refresh: Refresh
) -> None:
    await refresh()
    leagues = {league.id: league for league in await stored(db, MiniLeague)}
    for sent in LEAGUES:
        league = leagues[sent["id"]]
        assert (league.name, league.league_type) == (sent["name"], sent["league_type"])
        assert league.size == sent["rank_count"]
        if sent["league_type"] == "s":
            assert league.eligibility == LeagueEligibility.skipped_public
        elif sent["rank_count"] > CAP:
            assert league.eligibility == LeagueEligibility.skipped_size
        else:
            assert league.eligibility == LeagueEligibility.eligible
    assert {league.eligibility for league in leagues.values()} == set(LeagueEligibility)


async def test_league_size_and_type_at_the_edges(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl, caplog: pytest.LogCaptureFixture
) -> None:
    sizes = [("x", CAP), ("x", CAP + 1), ("q", CAP), ("q", CAP), ("s", 1)]
    classic = [
        {**league, "league_type": kind, "rank_count": size}
        for league, (kind, size) in zip(LEAGUES, sizes, strict=False)
    ]
    fpl.queue = [ok({**ENTRY, "leagues": {"classic": classic}})]
    await refresh()
    leagues = {league.id: league for league in await stored(db, MiniLeague)}
    assert [
        (leagues[sent["id"]].league_type, leagues[sent["id"]].eligibility.value) for sent in classic
    ] == [
        ("x", "eligible"),
        ("x", "skipped_size"),
        ("q", "eligible"),
        ("q", "eligible"),
        ("s", "skipped_public"),
    ]
    assert [record.message for record in caplog.records if "league_type" in record.message] == [
        "unknown league_type 'q'"
    ]


# --- The deadline lineup ---


def finished(**changes: Any) -> httpx.Response:
    """The substituted squad as my picks for G, with my own bank, value and rank."""
    return ok({**SUBSTITUTED, "entry_history": PICKS["entry_history"], **changes})


async def test_the_lineup_is_stored_as_it_was_at_the_deadline(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    fpl.queue = [ok(ENTRY), ok(HISTORY), finished()]
    assert (await refresh()).status == RunStatus.complete

    slots = {sent["element"]: sent["position"] for sent in SUBSTITUTED["picks"]}
    slots |= {356: 4, 112: 5, 154: 6, 124: 7, 480: 8, 368: 9, 366: 10, 346: 13, 334: 15}
    picks = await stored(db, GameweekPick)
    assert {pick.element_id: pick.position for pick in picks} == slots
    assert {pick.element_id: pick.multiplier for pick in picks} == {
        element: 2 if element == 411 else int(slot <= 11) for element, slot in slots.items()
    }
    assert [pick.element_id for pick in picks if pick.is_captain] == [411]
    assert [pick.element_id for pick in picks if pick.is_vice_captain] == [480]

    facts = await build_squad_facts(db, ME, G + 1, tough_run_fdr=Decimal("3.5"))
    assert (facts.players["112"].squad_slot, facts.players["112"].multiplier) == (5, 1)
    assert (facts.players["346"].squad_slot, facts.players["346"].multiplier) == (13, 0)


async def test_a_replaced_starter_who_is_not_stored_fails_the_run(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    await db.exec(
        delete(PlayerGameweekSnapshot).where(col(PlayerGameweekSnapshot.player_id) == 356)
    )
    await db.exec(delete(Player).where(col(Player.id) == 356))
    await db.commit()
    fpl.queue = [ok(ENTRY), ok(HISTORY), finished()]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error == "players [356] are not stored: run refresh-reference first"
    assert await counts(db) == NOTHING


def with_flags(flag: str, *elements: int) -> dict[str, Any]:
    return {"picks": [{**sent, flag: sent["element"] in elements} for sent in SUBSTITUTED["picks"]]}


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"automatic_subs": [{**FIRST_SUB, "element_in": 40}]}, id="in not a pick"),
        pytest.param({"automatic_subs": [{**FIRST_SUB, "element_out": 40}]}, id="out not a pick"),
        pytest.param({"automatic_subs": [{**FIRST_SUB, "element_in": 249}]}, id="in on the bench"),
        pytest.param({"automatic_subs": [{**FIRST_SUB, "element_out": 368}]}, id="out in the XI"),
        pytest.param(
            {"automatic_subs": [FIRST_SUB, {**SECOND_SUB, "element_in": 346}]}, id="in twice"
        ),
        pytest.param(
            {"automatic_subs": [FIRST_SUB, {**SECOND_SUB, "element_out": 112}]}, id="out twice"
        ),
        pytest.param(with_flags("is_captain"), id="no captain"),
        pytest.param(with_flags("is_captain", 411, 368), id="two captains"),
        pytest.param(with_flags("is_vice_captain"), id="no vice-captain"),
        pytest.param(with_flags("is_vice_captain", 411), id="captain is his own vice"),
        pytest.param(with_flags("is_captain", 251), id="captain on the bench"),
        pytest.param(with_flags("is_captain", 346), id="captain was a substitute"),
    ],
)
async def test_substitutions_that_do_not_match_the_picks_store_nothing(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl, changes: dict[str, Any]
) -> None:
    fpl.queue = [ok(ENTRY), ok(HISTORY), finished(**changes)]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error == "automatic substitutions do not match the picks"
    assert await counts(db) == NOTHING


# --- After a Free Hit ---

# Constructed, not this entry's data: its Triple Captain of GW16 is a Free Hit here. The squad of
# GW15 is the recorded one with two automatic substitutions.
FREE_HIT_HISTORY: dict[str, Any] = {
    **HISTORY,
    "chips": [
        {**chip, "name": "freehit"} if chip["event"] == G else chip for chip in HISTORY["chips"]
    ],
}
FREE_HIT_PICKS = {**PICKS, "active_chip": "freehit"}
BEFORE = f"entry/1/event/{G - 1}/picks/"
UNREADABLE = "the squad before the Free Hit of gameweek 16, gameweek 15, could not be read: "


def after_free_hit(*earlier: httpx.Response, entry: dict[str, Any] = ENTRY) -> list[Any]:
    """What FPL answers to a first run, and then for the earlier squad."""
    first = [ok(entry), ok(FREE_HIT_HISTORY), ok(FREE_HIT_PICKS), ok(TRANSFERS)]
    return [*first, *earlier]


async def picks_of(db: AsyncSession, gameweek: int) -> dict[int, tuple[int, int]]:
    return {
        pick.element_id: (pick.position, pick.multiplier)
        for pick in await stored(db, GameweekPick)
        if pick.gameweek == gameweek
    }


async def test_after_a_free_hit_the_squad_before_it_is_stored_too(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    fpl.queue = after_free_hit(ok(SUBSTITUTED))
    run = await refresh()
    assert (run.status, run.request_count, run.gameweek) == (RunStatus.complete, 5, G)
    assert fpl.paths == [*FIRST_RUN, BEFORE]
    assert await counts(db) == {**COUNTS, "GameweekPick": 30}

    # As it was at the deadline: 346 came in for 112, and 334 for 356.
    before = await picks_of(db, G - 1)
    assert before.keys() == {pick["element"] for pick in SUBSTITUTED["picks"]}
    assert (before[112], before[346]) == ((5, 1), (13, 0))
    assert (await picks_of(db, G)).keys() == {pick["element"] for pick in PICKS["picks"]}

    # The numbers of that gameweek stay those of the history.
    numbers = await db.get_one(ManagerGameweek, (ME, G - 1))
    sent = next(row for row in HISTORY["current"] if row["event"] == G - 1)
    assert SUBSTITUTED["entry_history"]["total_points"] != sent["total_points"]
    assert (numbers.total_points, numbers.bank) == (sent["total_points"], sent["bank"])

    facts = await build_squad_facts(db, ME, G + 1, tough_run_fdr=Decimal("3.5"))
    assert facts.players.keys() == {str(element) for element in before}
    assert (facts.squad_as_of_gameweek, facts.squad_from_gameweek) == (G, G - 1)

    fpl.requests.clear()
    fpl.queue = [ok(ENTRY), ok(FREE_HIT_HISTORY)]
    assert (await refresh()).request_count == 2
    assert fpl.paths == RE_RUN


async def test_a_squad_that_was_stored_at_the_time_is_not_fetched_again(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    assert (await refresh(earlier=timedelta(days=7))).gameweek == G - 1
    before = await picks_of(db, G - 1)
    fpl.requests.clear()
    fpl.queue = after_free_hit()
    assert (await refresh()).request_count == 4
    assert fpl.paths == FIRST_RUN
    assert await picks_of(db, G - 1) == before


@pytest.mark.parametrize("left", [0, 14])
async def test_a_complete_run_without_the_earlier_squad_is_made_good(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl, left: int
) -> None:
    """A database written before the earlier squad was asked for."""
    fpl.queue = after_free_hit(ok(SUBSTITUTED))
    await refresh()
    whole = await picks_of(db, G - 1)
    gone = list(whole)[left:]
    await db.exec(
        delete(GameweekPick).where(
            col(GameweekPick.gameweek) == G - 1, col(GameweekPick.element_id).in_(gone)
        )
    )
    await db.commit()
    # What is stored of the Free Hit gameweek is not FPL's any more, so a rewrite would show.
    await db.exec(update(ManagerGameweek).where(col(ManagerGameweek.gameweek) == G).values(bank=7))
    await db.exec(update(GameweekPick).where(col(GameweekPick.gameweek) == G).values(multiplier=3))
    await db.commit()
    played = await picks_of(db, G)
    fpl.requests.clear()
    fpl.queue = [ok(SUBSTITUTED)]
    run = await refresh()
    assert (run.status, run.request_count, run.gameweek) == (RunStatus.complete, 1, G)
    assert fpl.paths == [BEFORE]
    assert await picks_of(db, G - 1) == whole
    assert await picks_of(db, G) == played
    assert (await db.get_one(ManagerGameweek, (ME, G), populate_existing=True)).bank == 7


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.Response(404), "FPL has no picks for it"),
        (
            ok({**SUBSTITUTED, "automatic_subs": [{**FIRST_SUB, "element_in": 40}]}),
            "automatic substitutions do not match the picks",
        ),
    ],
    ids=["404", "not restorable"],
)
async def test_an_earlier_squad_that_cannot_be_read_fails_the_run(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl, answer: httpx.Response, reason: str
) -> None:
    fpl.queue = after_free_hit(answer)
    run = await refresh()
    assert (run.status, run.error) == (RunStatus.failed, UNREADABLE + reason)
    assert await counts(db) == NOTHING


async def test_two_free_hits_in_a_row_go_back_two_gameweeks(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    earlier = {"name": "freehit", "event": G - 1, "time": "2026-12-11T12:00:00Z"}
    history = {**FREE_HIT_HISTORY, "chips": [*FREE_HIT_HISTORY["chips"], earlier]}
    entry_history = {**SUBSTITUTED["entry_history"], "event": G - 2}
    fpl.queue = after_free_hit(ok({**SUBSTITUTED, "entry_history": entry_history}))
    fpl.queue[1] = ok(history)
    assert (await refresh()).status == RunStatus.complete
    assert fpl.paths == [*FIRST_RUN, f"entry/1/event/{G - 2}/picks/"]
    assert len(await picks_of(db, G - 2)) == 15


async def test_a_free_hit_in_the_first_gameweek_has_no_squad_before_it(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    """FPL does not allow it, so there is nothing to ask for."""
    fpl.queue = after_free_hit(entry={**ENTRY, "started_event": G})
    assert (await refresh()).status == RunStatus.complete
    assert fpl.paths == FIRST_RUN


# --- Running it again ---


async def test_a_re_run_adds_no_row_and_skips_picks_and_transfers(
    db: AsyncSession, refresh: Refresh, clock: FakeClock, fpl: FakeFpl
) -> None:
    await refresh()
    discovered = {league.id: league.discovered_at for league in await stored(db, MiniLeague)}
    fpl.requests.clear()
    clock.now += 3600
    again = await refresh()
    assert fpl.paths == RE_RUN
    assert (again.status, again.request_count) == (RunStatus.complete, 2)
    assert await counts(db) == COUNTS
    assert {row.id: row.discovered_at for row in await stored(db, MiniLeague)} == discovered

    # The history is the newer source now, and the chip of G is still known.
    g = await db.get_one(ManagerGameweek, (ME, G))
    assert g.total_points == HISTORY["current"][-1]["total_points"]
    assert g.active_chip == PICKS["active_chip"]


async def test_the_next_gameweek_fetches_picks_and_transfers_again(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    assert (await refresh(earlier=timedelta(days=7))).gameweek == G - 1
    fpl.requests.clear()
    assert (await refresh()).gameweek == G
    assert fpl.paths == FIRST_RUN
    assert await counts(db) == {**COUNTS, "GameweekPick": 30}


async def test_picks_stored_without_an_entry_run_do_not_hide_the_transfers(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    """The entry was a rival first: a league run stored its picks and never its transfers."""
    sent = {pick["element"] for pick in PICKS["picks"]}
    others = {row["element_out"] for row in TRANSFERS} - sent
    db.add(Manager(id=ME, entry_name="Team 1", player_name="M", is_me=False, updated_at=FETCHED_AT))
    await db.flush()
    db.add(
        GameweekPick(
            manager_id=ME,
            gameweek=G,
            element_id=min(others),
            position=1,
            multiplier=1,
            is_captain=False,
            is_vice_captain=False,
        )
    )
    await db.commit()
    await refresh()
    assert fpl.paths == FIRST_RUN
    assert await counts(db) == COUNTS  # and a pick FPL did not send is gone


async def test_another_entry_id_becomes_the_only_me(db: AsyncSession, refresh: Refresh) -> None:
    db.add(Manager(id=7, entry_name="T", player_name="M", is_me=True, updated_at=FETCHED_AT))
    await db.commit()
    assert (await refresh()).status == RunStatus.complete
    assert {row.id: row.is_me for row in await stored(db, Manager)} == {7: False, ME: True}


# --- Refusals and failures ---


async def test_an_unknown_entry_is_refused(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    run = await refresh(0)
    assert fpl.paths == ["entry/0/"]
    assert (run.status, run.error) == (RunStatus.failed, "FPL has no entry 0")
    assert run.error.startswith(UNKNOWN_ENTRY_ERROR)  # how the report endpoint recognises it
    assert (run.target_id, run.request_count) == (0, 1)
    assert await counts(db) == NOTHING


async def test_picks_that_are_not_published_yet(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    fpl.queue = [ok(ENTRY), ok(HISTORY), httpx.Response(404)]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error == "picks for gameweek 16 are not yet available from FPL"
    assert await counts(db) == NOTHING


@pytest.mark.parametrize("answered", [1, 2, 3])
async def test_any_failed_request_fails_the_run_with_no_domain_rows(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl, answered: int
) -> None:
    bodies = [ENTRY, HISTORY, PICKS]
    fpl.queue = [ok(body) for body in bodies[:answered]]
    fpl.queue += [httpx.Response(503) for _ in range(4)]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error is not None and FIRST_RUN[answered] in run.error
    assert run.request_count == answered + 4
    assert await counts(db) == NOTHING

    assert (await refresh()).status == RunStatus.complete
    assert await counts(db) == COUNTS


async def test_a_chip_the_model_does_not_know_fails_loudly(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    fpl.queue = [ok(ENTRY), ok(HISTORY), ok({**PICKS, "active_chip": "mystery"})]
    run = await refresh()
    assert run.status == RunStatus.failed
    assert run.error is not None and "mystery" in run.error
    assert await counts(db) == NOTHING


async def test_players_that_are_not_stored_are_named_as_the_cause(
    db: AsyncSession, client: FplClient, clock: FakeClock
) -> None:
    run = await refresh_entry(db, client, ME, size_cap=CAP, now=clock.utc_now)
    assert run.status == RunStatus.failed
    assert run.error is not None and "refresh-reference" in run.error
    assert await counts(db) == NOTHING


async def test_before_the_first_deadline_there_is_nothing_to_show(
    db: AsyncSession, client: FplClient, fpl: FakeFpl
) -> None:
    with pytest.raises(GameweekNotLive) as caught:
        await refresh_entry(
            db, client, ME, size_cap=CAP, now=lambda: datetime(2026, 8, 1, tzinfo=UTC)
        )
    assert caught.value.gw is None
    assert fpl.paths == ["bootstrap-static/"]
    assert await stored(db, IngestionRun) == []
    assert await counts(db) == NOTHING


async def test_a_second_run_at_the_same_time_is_refused(
    db: AsyncSession, refresh: Refresh, fpl: FakeFpl
) -> None:
    db.add(
        IngestionRun(
            kind=RunKind.entry,
            target_id=ME,
            gameweek=G,
            status=RunStatus.running,
            started_at=FETCHED_AT,
        )
    )
    await db.commit()
    with pytest.raises(RunInProgress):
        await refresh()
    assert fpl.requests == []


# --- The command line ---


async def test_the_commands_store_the_squad(
    db: AsyncSession, command: Callable[..., Any], fpl: FakeFpl, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await command(["refresh-reference"]) == 0
    assert await command(["refresh-entry"]) == 0
    assert fpl.paths == ["bootstrap-static/", "fixtures/", *FIRST_RUN]
    assert await counts(db) == COUNTS
    assert capsys.readouterr().out.splitlines() == [
        "reference run for gameweek 16: complete, 2 FPL requests",
        "entry run for gameweek 16: complete, 4 FPL requests",
    ]
    assert await command(["refresh-reference", "--force"]) == 0
    assert fpl.paths[-2:] == ["bootstrap-static/", "fixtures/"]


async def test_a_failed_command_says_why_and_exits_1(
    command: Callable[..., Any], fpl: FakeFpl, capsys: pytest.CaptureFixture[str]
) -> None:
    fpl.queue = [httpx.Response(403)]
    assert await command(["refresh-reference"]) == 1
    assert "FPL answered 403" in capsys.readouterr().err


async def test_refresh_entry_needs_an_entry_id(
    command: Callable[..., Any],
    environment: pytest.MonkeyPatch,
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    environment.delenv("DELTAXI_ENTRY_ID")
    assert await command(["refresh-entry"]) == 1
    assert "DELTAXI_ENTRY_ID" in capsys.readouterr().err
    assert fpl.requests == []


async def test_a_refusal_is_explained(
    command: Callable[..., Any], clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    clock.now -= timedelta(days=200).total_seconds()
    assert await command(["refresh-entry"]) == 1
    assert "no deadline has passed yet this season" in capsys.readouterr().err


async def test_a_run_left_behind_is_named(
    db: AsyncSession, command: Callable[..., Any], capsys: pytest.CaptureFixture[str]
) -> None:
    left = IngestionRun(kind=RunKind.reference, status=RunStatus.running, started_at=FETCHED_AT)
    db.add(left)
    await db.commit()
    assert await command(["refresh-reference"]) == 1
    message = capsys.readouterr().err
    assert str(left.id) in message
    assert "running since 2026-12-22 09:43:54 UTC" in message
    assert "killed" in message
    (row,) = await stored(db, IngestionRun)
    assert row.status == RunStatus.running  # recovery belongs to the scheduler


async def test_an_unreachable_database_is_explained(
    command: Callable[..., Any],
    environment: pytest.MonkeyPatch,
    closed_port: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    environment.setenv("DELTAXI_DATABASE_URL", f"postgresql+psycopg://127.0.0.1:{closed_port}/x")
    assert await command(["refresh-reference"]) == 1
    assert "database" in capsys.readouterr().err


async def test_a_failing_write_does_not_print_what_it_was_writing(
    db: AsyncSession,
    command: Callable[..., Any],
    environment: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def impatient_engine(database_url: str) -> AsyncEngine:
        engine = create_engine(database_url)

        @event.listens_for(engine.sync_engine, "begin")
        def give_up_soon(connection: Any) -> None:
            connection.exec_driver_sql("SET LOCAL lock_timeout = '200ms'")

        return engine

    environment.setattr(cli, "create_engine", impatient_engine)
    assert await command(["refresh-reference"]) == 0
    connection = await db.connection()
    await connection.execute(text(f'LOCK TABLE "{MiniLeague.__tablename__}" IN SHARE MODE'))
    assert await command(["refresh-entry"]) == 1
    await db.rollback()

    message = capsys.readouterr().err
    assert "lock timeout" in message
    assert "parameters" not in message
    assert LEAGUES[0]["name"] not in message
    assert await counts(db) == NOTHING
