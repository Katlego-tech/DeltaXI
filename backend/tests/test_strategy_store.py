"""The stored strategy results, on the worked squad of the strategy design and real PostgreSQL.

The squad is constructed (see `test_strategies`). INVENTED DATA: leagues 9001 to 9006, their
managers, totals and picks.
"""

from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from league_example import (
    add_league_run,
    add_managers,
    add_mini_league,
    add_picks,
    add_standings,
)
from sqlalchemy import delete
from sqlmodel import Session, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from test_report_facts import ME, S, play_free_hit, store, worked_rows
from test_strategies import (
    ALYSSON,
    FETCHED,
    GROSS,
    GW,
    IDS,
    ISAK,
    RAYA,
    REGISTRY,
    WORKED,
    Failing,
    G,
    context,
    default_settings,  # noqa: F401  (an autouse fixture)
    expected_hash,
    played,
    squad,
    thresholds,
)

import app.strategies as strategies
from app.models import (
    ChipName,
    LeagueEligibility,
    LeagueEntry,
    NarrativeStatus,
    Player,
    PlayerGameweekSnapshot,
    RunStatus,
    StrategyResult,
)
from app.report.facts import IncompleteData, NoSquadYet
from app.strategies.store import (
    build_context,
    read_eligible_leagues,
    read_results,
    refresh_strategies,
)

HOUR = timedelta(hours=1)
RIVAL = 8001


@pytest.fixture
def stored(session: Session) -> None:
    """The worked squad's rows, and for everyone else the league-wide rows the strategies read."""
    ctx, rows = context(), worked_rows()
    real_ahead = {row.id: row for row in rows.fixtures if row.gameweek in range(GW, GW + 5)}
    views = {view.element_id: view for view in ctx.players}
    others = {
        view.element_id: Player(
            id=view.element_id,
            web_name=view.web_name,
            first_name="",
            second_name="",
            team_id=view.team_id,
            position=view.position,
            removed=view.removed,
            updated_at=FETCHED,
        )
        for view in views.values()
    }
    everything = replace(
        rows,
        teams={team.id: team for team in ctx.teams} | rows.teams,
        players=others | rows.players,
        snapshots={id_: view.snapshot for id_, view in views.items()} | rows.snapshots,
        # The report's rows have kick-off times; its rows for past gameweeks are constructed.
        fixtures=list(({row.id: row for row in ctx.fixtures} | real_ahead).values()),
        chip_windows=ctx.chip_windows,
    )
    store(session, everything)


async def refresh(db: AsyncSession, hours: int = 0, **changes: str) -> list[StrategyResult]:
    """Refresh as the facts step does, `hours` after the first time."""
    db.expire_all()
    results = await refresh_strategies(
        db, ME, GW, thresholds=thresholds(**changes), generated_at=FETCHED + hours * HOUR
    )
    await db.commit()
    return results


def rows_in(session: Session) -> list[StrategyResult]:
    session.expire_all()
    return list(session.exec(select(StrategyResult)))


def keys(results: list[StrategyResult]) -> list[tuple[str, int | None]]:
    return [(row.strategy_id, row.league_id) for row in results]


async def test_the_worked_examples_are_stored(
    stored: None, session: Session, db: AsyncSession
) -> None:
    results = await refresh(db)
    assert keys(results) == [(id_, None) for id_ in IDS]  # no league: minileague says so
    rows = {row.strategy_id: row for row in rows_in(session)}
    assert len(rows) == len(WORKED)
    for strategy_id, facts, verdict in WORKED:
        row = rows[strategy_id]
        assert (row.facts, row.verdict) == (facts, verdict)
        assert row.facts_hash == expected_hash(facts, verdict)
        assert (row.manager_id, row.gameweek, row.league_id) == (ME, GW, None)
        assert (row.explanation, row.explanation_status) == (None, NarrativeStatus.not_requested)
        assert row.generated_at == FETCHED


async def test_the_caller_commits(stored: None, session: Session, db: AsyncSession) -> None:
    await refresh_strategies(db, ME, GW, thresholds=thresholds(), generated_at=FETCHED)
    assert rows_in(session) == []
    await db.rollback()
    assert rows_in(session) == []


async def test_unchanged_facts_store_no_row_and_are_dated_again(
    stored: None, session: Session, db: AsyncSession
) -> None:
    first = [row.id for row in await refresh(db)]
    assert [row.id for row in await refresh(db, hours=1)] == first
    assert {row.id for row in rows_in(session)} == set(first)
    assert {row.generated_at for row in rows_in(session)} == {FETCHED + HOUR}


async def test_a_changed_threshold_stores_one_row_and_changing_back_none(
    stored: None, session: Session, db: AsyncSession
) -> None:
    before = {row.id: row for row in await refresh(db)}
    [template] = [row for row in rows_in(session) if row.strategy_id == "template"]
    template.explanation = {"sentences": []}
    template.explanation_status = NarrativeStatus.ok
    template.model = "constructed"
    session.commit()

    changed = await refresh(db, hours=1, template_ownership_pct="26.0")
    [new] = [row for row in changed if row.id not in before]
    assert (new.strategy_id, new.facts["threshold"]) == ("template", "26.0")
    assert (new.generated_at, new.explanation) == (FETCHED + HOUR, None)
    assert new.explanation_status == NarrativeStatus.not_requested
    assert len(rows_in(session)) == len(IDS) + 1
    new_id = new.id

    back = await refresh(db, hours=2)
    assert [row.id for row in back] == list(before)
    assert len(rows_in(session)) == len(IDS) + 1
    dates = {row.id: row.generated_at for row in rows_in(session)}
    assert dates == dict.fromkeys(before, FETCHED + 2 * HOUR) | {new_id: FETCHED + HOUR}
    assert (back[0].explanation, back[0].explanation_status, back[0].model) == (
        {"sentences": []},
        NarrativeStatus.ok,
        "constructed",
    )


async def test_new_wording_reaches_facts_that_did_not_change(
    stored: None, session: Session, db: AsyncSession
) -> None:
    """Constructed: rows written before the wording of a verdict changed."""
    await refresh(db)
    for row in rows_in(session):
        row.verdict = row.verdict | {"summary": f"Old wording of {row.strategy_id}."}
        row.facts_hash = expected_hash(row.facts, row.verdict)
    session.commit()

    await refresh(db, hours=1)
    served = await read_results(db, ME, GW, [])
    assert [(x.strategy.id, x.row.facts, x.row.verdict) for x in served if x.row] == WORKED
    # The hash covers the verdict, so the new wording is a new row; the old one is dated earlier.
    old = [row for row in rows_in(session) if row.verdict["summary"].startswith("Old wording")]
    assert (len(old), {row.generated_at for row in old}) == (len(WORKED), {FETCHED})


async def test_incomplete_data_stores_nothing(
    stored: None, session: Session, db: AsyncSession
) -> None:
    drop_snapshot(session, RAYA)
    with pytest.raises(IncompleteData, match=f"snapshot of player {RAYA} for gameweek {GW}"):
        await refresh(db)
    with pytest.raises(NoSquadYet):
        await build_context(db, ME, GW + 1, thresholds())
    await db.commit()
    assert rows_in(session) == []


async def test_a_failed_strategy_stores_no_row(
    stored: None, session: Session, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = [row.id for row in await refresh(db)]
    broken = Failing()
    broken.id = "template"
    monkeypatch.setattr(strategies, "REGISTRY", (broken, *REGISTRY[1:]))
    results = await refresh(db, hours=1, template_ownership_pct="26.0")
    assert [row.id for row in results] == before[1:]
    assert {row.id for row in rows_in(session)} == set(before)


# --- The context ---


def drop_snapshot(session: Session, player_id: int) -> None:
    session.execute(
        delete(PlayerGameweekSnapshot).where(col(PlayerGameweekSnapshot.player_id) == player_id)
    )
    session.commit()


async def test_the_context_holds_the_whole_season_and_every_player(
    stored: None, session: Session, db: AsyncSession
) -> None:
    ctx = await build_context(db, ME, GW, thresholds())
    assert (ctx.gameweek, ctx.squad_as_of_gameweek, ctx.squad_from_gameweek) == (GW, G, G)
    assert (ctx.league, ctx.leagues) == (None, [])
    assert (len(ctx.players), len(ctx.teams)) == (675, 20)
    assert (len(ctx.fixtures), len(ctx.chip_windows)) == (380, 8)
    assert ctx.squad.players == squad().players
    assert ctx.thresholds == thresholds()


async def test_a_player_without_a_snapshot_for_the_gameweek_is_left_out(
    stored: None, session: Session, db: AsyncSession
) -> None:
    """Constructed: the only row of Groß is moved to the gameweek before."""
    session.get_one(PlayerGameweekSnapshot, (GROSS, GW)).gameweek = G
    session.commit()
    ctx = await build_context(db, ME, GW, thresholds())
    assert len(ctx.players) == 674
    assert GROSS not in {view.element_id for view in ctx.players}


async def test_only_my_chip_plays_count(stored: None, session: Session, db: AsyncSession) -> None:
    add_managers(session, {RIVAL: ("Invented entry", "Invented manager")}, ME)
    theirs = played(ChipName.wildcard, 5)
    theirs.manager_id = RIVAL
    session.add_all([theirs, played(ChipName.bboost, 10)])
    session.commit()
    ctx = await build_context(db, ME, GW, thresholds())
    assert [(play.manager_id, play.name) for play in ctx.chip_plays] == [(ME, ChipName.bboost)]


# --- Leagues ---


def add_league(
    session: Session,
    league_id: int,
    totals: Mapping[int, int],
    *,
    run: RunStatus | None = RunStatus.complete,
    **columns: Any,
) -> None:
    """An invented league, `totals` in rank order."""
    add_mini_league(session, league_id, **columns)
    standings = [
        {"manager_id": manager, "rank": rank, "total": total}
        for rank, (manager, total) in enumerate(totals.items(), start=1)
    ]
    add_standings(session, standings, league_id=league_id, gameweek=G)
    if run is not None:
        add_league_run(session, run, league_id=league_id, gameweek=G)


@pytest.fixture
def rivals(stored: None, session: Session) -> None:
    """Two invented rivals. 8001 has my squad with Isak for Alysson; 8002 has no stored picks."""
    names = {id_: (f"Invented entry {id_}", f"Invented manager {id_}") for id_ in (RIVAL, 8002)}
    add_managers(session, names, ME)
    mine = sorted(worked_rows().picks, key=lambda pick: pick.position)
    theirs = [
        [ISAK if pick.element_id == ALYSSON else pick.element_id, pick.multiplier] for pick in mine
    ]
    add_picks(session, {str(RIVAL): theirs}, gameweek=G)


async def test_a_league_run_that_stored_no_standings_is_not_ingested(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    add_league(session, 9002, {ME: 720, RIVAL: 709})
    add_mini_league(session, 9003)  # grown past the cap, then found eligible again
    add_league_run(session, RunStatus.complete, league_id=9003, gameweek=G)
    session.commit()
    assert [league.id for league in await read_eligible_leagues(db, G)] == [9002]


async def test_each_ingested_eligible_league_gets_a_row(
    rivals: None, session: Session, db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    add_league(session, 9002, {ME: 720, RIVAL: 709}, run=RunStatus.partial)
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    add_league(session, 9003, {RIVAL: 760, ME: 720}, eligibility=LeagueEligibility.skipped_size)
    add_league(session, 9004, {RIVAL: 760, ME: 720}, run=None)
    add_league(session, 9005, {RIVAL: 760, ME: 720}, run=RunStatus.failed)
    add_league(session, 9006, {8002: 760})  # neither picks nor me: its metrics raise

    results = await refresh(db)

    assert keys(results) == [
        *((id_, None) for id_ in IDS[:5]),
        *(("minileague", x) for x in (9001, 9002)),
    ]
    assert "league 9006" in caplog.text
    behind, leading = results[5:]
    # One of two entries owns Isak, and I do not: 0 - 100 * 1/2.
    threat = " Biggest rank threats: Isak (net exposure -50.00)."
    assert behind.verdict["summary"] == (
        "You are 40 points behind the leader of league 9001 with 26 gameweeks left, so you need "
        "1.54 points per gameweek, below the 2.0 chase threshold: cover rival threats." + threat
    )
    assert behind.facts["differentials_vs_leader"] == [
        {"element_id": ALYSSON, "web_name": "Alysson", "my_multiplier": 1, "rival_multiplier": 0},
        {"element_id": ISAK, "web_name": "Isak", "my_multiplier": 0, "rival_multiplier": 1},
    ]
    assert leading.verdict["summary"] == (
        "You lead league 9002 by 11 points with 26 gameweeks left: cover rival threats." + threat
    )
    assert [row["league_id"] for row in results[0].facts["leagues"]] == [9001, 9002]


async def test_a_league_asset_without_a_player_view_leaves_a_trace(
    rivals: None, session: Session, db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    """Constructed: Isak, the only rank threat, has no snapshot for the gameweek."""
    caplog.set_level("INFO", logger="app.strategies.store")
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    drop_snapshot(session, ISAK)
    row = (await refresh(db))[-1]
    assert row.facts["rank_threats"] == []
    [record] = [r for r in caplog.records if r.name == "app.strategies.store"]
    assert (record.levelname, record.getMessage()) == (
        "INFO",
        f"league 9001: element {ISAK} is left out, it has no snapshot for gameweek {GW}",
    )


async def test_a_changed_league_stores_a_row_for_that_league_only(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    for league_id in (9001, 9002):
        add_league(session, league_id, {RIVAL: 760, ME: 720})
    before = {row.id for row in await refresh(db)}
    after = await refresh(db, hours=1)
    assert {row.id for row in after} == before
    assert {(row.league_id, row.generated_at) for row in rows_in(session)} == {
        (league_id, FETCHED + HOUR) for league_id in (None, 9001, 9002)
    }

    session.exec(
        select(LeagueEntry).where(LeagueEntry.league_id == 9002, LeagueEntry.rank == 1)
    ).one().total = 772
    session.commit()
    [new] = [row for row in await refresh(db, hours=2) if row.id not in before]
    assert (new.strategy_id, new.league_id, new.facts["gap"]) == ("minileague", 9002, 52)


async def test_a_leader_without_picks_leaves_the_gap_without_a_comparison(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    add_league(session, 9001, {8002: 760, ME: 720, RIVAL: 700}, run=RunStatus.partial)
    row = (await refresh(db))[-1]
    assert (row.facts["gap"], row.facts["compared_against"]) == (40, "leader")
    assert row.facts["differentials_vs_leader"] == []
    assert row.verdict["summary"].endswith(" Computed over 2 of 3 entries (partial).")


async def test_a_league_of_one_has_nobody_to_compare_with(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    add_league(session, 9001, {ME: 720})
    row = (await refresh(db))[-1]
    assert (row.league_id, row.facts["compared_against"]) == (9001, None)
    assert row.verdict["summary"] == (
        "You lead league 9001 with 26 gameweeks left: cover rival threats."
    )


# --- After a Free Hit ---


async def test_after_a_free_hit_the_strategies_read_the_squad_given_back(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    """Constructed: my Free Hit squad of GW12 has Isak for Alysson, as the rival's squad has."""
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    play_free_hit(session)
    results = await refresh(db)
    assert {
        (row.facts["squad_as_of_gameweek"], row.facts["squad_from_gameweek"]) for row in results
    } == {(G, S)}

    captaincy, tactics = results[3], results[-1]
    assert captaincy.verdict["summary"].startswith("Your GW11 captain Haaland ranks 8 of 11")
    assert captaincy.verdict["fact_refs"][0] == "/squad_from_gameweek"
    assert tactics.facts["gameweeks_remaining"] == 26
    # The rival's squad is that of GW12, and so are the standings; my side is the squad of GW11.
    assert tactics.facts["differentials_vs_leader"] == [
        {"element_id": ALYSSON, "web_name": "Alysson", "my_multiplier": 1, "rival_multiplier": 0},
        {"element_id": ISAK, "web_name": "Isak", "my_multiplier": 0, "rival_multiplier": 1},
    ]
    [threat] = tactics.facts["rank_threats"]
    assert (threat["element_id"], threat["net_exposure_pp"]) == (ISAK, "-50.00")


async def test_a_league_without_a_free_hit_reads_one_gameweek(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    """My picks of an earlier gameweek are not mixed in."""
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    before = {row.id for row in await refresh(db)}
    mine = sorted(worked_rows().picks, key=lambda pick: pick.position)
    earlier = [[pick.element_id, pick.multiplier] for pick in mine]
    add_picks(session, {str(ME): earlier}, gameweek=S)
    assert {row.id for row in await refresh(db, hours=1)} == before
