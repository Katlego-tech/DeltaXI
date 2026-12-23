"""The strategies when rivals played Free Hit in the last gameweek.

INVENTED DATA: leagues 9001 and 9002, their entries, totals, chips and picks. The squad is
constructed (see `test_strategies`) and its players are real.
"""

from dataclasses import replace
from datetime import datetime
from typing import Any

import pytest
from league_example import add_picks, get
from sqlalchemy import delete
from sqlmodel import Session, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from test_api_report import HOUR
from test_api_report import now as now  # fixtures
from test_api_strategies import facts_step
from test_api_strategies import ready as ready
from test_report_facts import ME, G, S, worked_rows
from test_strategies import (
    ALYSSON,
    GROSS,
    HAALAND,
    ISAK,
    RAYA,
    context,
    default_settings,  # noqa: F401  (an autouse fixture)
    dump,
    judge,
    league,
)
from test_strategy_minileague import CASE_A, invented_league, tactics
from test_strategy_store import RIVAL, add_league, refresh
from test_strategy_store import rivals as rivals
from test_strategy_store import stored as stored

from app.models import ChipName, GameweekPick, ManagerGameweek, StrategyResult
from app.strategies import RivalFreeHits

OTHER = 8002


def told(earlier: int, free_hit: int) -> dict[str, Any]:
    return {
        "chip": "freehit",
        "gameweek": G,
        "earlier_squads": earlier,
        "free_hit_squads": free_hit,
    }


def field_squad(
    session: Session, manager_id: int, gameweek: int, chip: ChipName | None, *, isak: bool
) -> None:
    """My squad with Isak or Groß for Alysson, and Raya as captain with Groß."""
    mine = sorted(worked_rows().picks, key=lambda pick: pick.position)
    captain = HAALAND if isak else RAYA
    slots = [
        [
            (ISAK if isak else GROSS) if pick.element_id == ALYSSON else pick.element_id,
            2 if pick.element_id == captain else min(pick.multiplier, 1),
        ]
        for pick in mine
    ]
    theirs = delete(GameweekPick).where(
        col(GameweekPick.manager_id) == manager_id, col(GameweekPick.gameweek) == gameweek
    )
    session.execute(theirs)
    add_picks(session, {str(manager_id): slots}, gameweek=gameweek)
    session.add(
        ManagerGameweek(
            manager_id=manager_id,
            gameweek=gameweek,
            points=50,
            total_points=700,
            bank=0,
            value=1000,
            event_transfers=0,
            event_transfers_cost=0,
            points_on_bench=0,
            active_chip=chip,
        )
    )
    session.commit()


@pytest.fixture
def free_hit(rivals: None, session: Session) -> None:
    """My rival's squad of GW12 is a Free Hit squad."""
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    field_squad(session, RIVAL, G, ChipName.freehit, isak=True)


def by_strategy(results: list[StrategyResult]) -> dict[str, StrategyResult]:
    return {row.strategy_id: row for row in results}


def league_ownership(rows: dict[str, StrategyResult]) -> tuple[list[str], str, list[str]]:
    """Whom I lack in the league, Haaland's league EO, and the players of the comparison."""
    [block] = rows["template"].facts["leagues"]
    options = {row["element_id"]: row for row in rows["captaincy"].facts["options"]}
    return (
        [player["web_name"] for player in block["lacking"]],
        options[HAALAND]["leagues"][0]["ml_eo_pct"],
        [row["web_name"] for row in rows["minileague"].facts["differentials_vs_leader"]],
    )


def blocks(rows: dict[str, StrategyResult]) -> list[Any]:
    """`rival_free_hits` of the league, in each strategy that reads leagues."""
    return [
        rows["template"].facts["leagues"][0]["rival_free_hits"],
        rows["captaincy"].facts["leagues"][0]["rival_free_hits"],
        rows["minileague"].facts["rival_free_hits"],
    ]


async def test_the_squad_a_rival_has_back_is_counted(
    free_hit: None, session: Session, db: AsyncSession
) -> None:
    field_squad(session, RIVAL, S, None, isak=False)
    rows = by_strategy(await refresh(db))
    assert league_ownership(rows) == (["Groß"], "150.00", ["Raya", "Alysson", "Groß"])
    assert blocks(rows) == [told(1, 0)] * 3
    sentence = (
        " 1 of your rivals played Free Hit in GW12; the squad FPL has given back to them is "
        "counted."
    )
    for name in ("template", "minileague"):
        assert rows[name].verdict["summary"].endswith(sentence)
    assert "rivals" not in rows["captaincy"].verdict["summary"]


async def test_without_the_earlier_squad_the_free_hit_squad_is_counted(
    free_hit: None, session: Session, db: AsyncSession
) -> None:
    rows = by_strategy(await refresh(db))
    assert league_ownership(rows) == (["Isak"], "200.00", ["Alysson", "Isak"])
    assert blocks(rows) == [told(0, 1)] * 3
    before = {row.id for row in rows.values()}

    # Once it is stored, the next facts step counts it.
    field_squad(session, RIVAL, S, None, isak=False)
    rows = by_strategy(await refresh(db, hours=1))
    assert blocks(rows) == [told(1, 0)] * 3
    assert {n for n, row in rows.items() if row.id not in before} == {
        "template",
        "captaincy",
        "minileague",
    }


async def test_only_the_leagues_of_that_rival_say_so(
    free_hit: None, session: Session, db: AsyncSession
) -> None:
    field_squad(session, OTHER, G, None, isak=True)
    add_league(session, 9002, {OTHER: 760, ME: 720})
    results = await refresh(db)
    rows = by_strategy(results)
    for facts in (rows["template"].facts, rows["captaincy"].facts):
        assert {row["league_id"]: row["rival_free_hits"] for row in facts["leagues"]} == {
            9001: told(0, 1),
            9002: None,
        }
    assert [row.facts["rival_free_hits"] for row in results[5:]] == [told(0, 1), None]


async def test_a_rival_without_picks_of_the_gameweek_stays_missing(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    field_squad(session, OTHER, S, None, isak=False)
    add_league(session, 9001, {RIVAL: 760, ME: 720, OTHER: 700})
    rows = by_strategy(await refresh(db))
    assert (rows["minileague"].facts["n_entries"], blocks(rows)) == (2, [None] * 3)


async def test_my_own_free_hit_is_not_a_rivals(
    rivals: None, session: Session, db: AsyncSession
) -> None:
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    session.get_one(ManagerGameweek, (ME, G)).active_chip = ChipName.freehit
    session.commit()
    assert blocks(by_strategy(await refresh(db))) == [None] * 3


async def test_the_league_screens_still_show_the_free_hit_squad(
    ready: None, free_hit: None, session: Session, db: AsyncSession, now: datetime
) -> None:
    async def league_screens() -> list[Any]:
        paths = ("overview", "differentials", f"entries/{RIVAL}/squad")
        bodies = [(await get(f"/leagues/9001/{path}")).json() for path in paths]
        return [{k: v for k, v in body.items() if k != "computed_at"} for body in bodies]

    await facts_step(db, now - HOUR)
    before = await league_screens()
    assert {row["element_id"] for row in before[1]["rows"]} == {ALYSSON, ISAK}
    field_squad(session, RIVAL, S, None, isak=False)
    await facts_step(db, now)
    assert await league_screens() == before
    detail = (await get("/strategies/minileague?league_id=9001")).json()
    assert detail["facts"]["rival_free_hits"] == told(1, 0)
    assert ISAK not in {row["element_id"] for row in detail["facts"]["differentials_vs_leader"]}


async def test_rows_stored_before_the_field_existed_are_still_served(
    ready: None, free_hit: None, session: Session, db: AsyncSession, now: datetime
) -> None:
    await facts_step(db, now - HOUR)
    for row in session.exec(select(StrategyResult)):
        new = {"rival_free_hits"} | ({"leagues"} if row.strategy_id == "captaincy" else set())
        row.facts = {key: value for key, value in row.facts.items() if key not in new}
        if row.strategy_id == "template":
            [block] = row.facts["leagues"]
            block = {key: value for key, value in block.items() if key not in new}
            row.facts = row.facts | {"leagues": [block]}
    session.commit()
    for path in ("template", "captaincy", "minileague?league_id=9001"):
        response = await get(f"/strategies/{path}")
        assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("earlier", "free_hit", "sentence"),
    [
        (
            1,
            0,
            "1 of your rivals played Free Hit in GW12; the squad FPL has given back to them is "
            "counted.",
        ),
        (
            3,
            0,
            "3 of your rivals played Free Hit in GW12; the squad FPL has given back to each is "
            "counted.",
        ),
        (
            0,
            2,
            "2 of your rivals played Free Hit in GW12; their earlier squad is not stored, so the "
            "Free Hit squad is counted.",
        ),
        (
            2,
            1,
            "Some of your rivals played Free Hit in GW12: the squad FPL has given back is counted "
            "for 2, and for 1 more it is not stored, so the Free Hit squad is counted.",
        ),
    ],
)
def test_the_sentence_and_the_facts_it_cites(earlier: int, free_hit: int, sentence: str) -> None:
    block = RivalFreeHits(
        chip="freehit", gameweek=G, earlier_squads=earlier, free_hit_squads=free_hit
    )
    fields = ("chip", "gameweek", "earlier_squads", "free_hit_squads")
    quiet = league(9001, {HAALAND: ("100.00", "150.00")})
    partial = league(9002, {HAALAND: ("100.00", "150.00")}, n_entries=12)
    leagues = [replace(quiet, rival_free_hits=block), partial]
    _, template = judge("template", context(leagues=leagues))
    assert f"you own 1 of 1. {sentence} League 9002" in template.summary
    cited = [ref for ref in template.fact_refs if "rival_free_hits" in ref]
    assert cited == [f"/leagues/0/rival_free_hits/{field}" for field in fields]

    without, before = tactics(invented_league(CASE_A))
    facts, verdict = tactics(replace(invented_league(CASE_A), rival_free_hits=block))
    assert dump(facts) == dump(without) | {"rival_free_hits": told(earlier, free_hit)}
    assert verdict.summary == f"{before.summary} {sentence}"
    assert verdict.fact_refs == [
        *before.fact_refs,
        *(f"/rival_free_hits/{field}" for field in fields),
    ]
