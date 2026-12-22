"""What the API serves when Free Hit was played in the last gameweek.

The squad is constructed (see `play_free_hit`), not a manager's data; its players are real.
INVENTED DATA: league 9001, its rival, totals and picks.
"""

from datetime import datetime
from typing import Any

import pytest
from league_example import assert_error, get
from sqlalchemy import delete, update
from sqlmodel import Session, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from test_api_report import HOUR
from test_api_report import now as now  # fixtures
from test_api_strategies import facts_step
from test_api_strategies import ready as ready
from test_report_facts import AFTER_FREE_HIT, ALYSSON, GW, ISAK, ME, G, S, play_free_hit
from test_strategies import default_settings  # noqa: F401  (an autouse fixture)
from test_strategy_store import RIVAL, add_league
from test_strategy_store import rivals as rivals
from test_strategy_store import stored as stored

from app.models import GameweekPick, Manager, Report

pytestmark = pytest.mark.usefixtures("ready", "rivals")


@pytest.fixture
async def free_hit(ready: None, rivals: None, session: Session) -> None:
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    play_free_hit(session)


@pytest.fixture
async def served(free_hit: None, db: AsyncSession, now: datetime) -> None:
    await facts_step(db, now - HOUR)


async def body(path: str) -> dict[str, Any]:
    response = await get(path)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    assert (found["squad_as_of_gameweek"], found["squad_from_gameweek"]) == (G, S)
    return found


async def test_the_report_is_about_the_squad_given_back(served: None) -> None:
    facts = (await body("/report"))["facts"]
    del facts["source"]
    assert facts == AFTER_FREE_HIT


async def test_the_strategies_are_about_the_squad_given_back(served: None) -> None:
    rows = {row["strategy_id"]: row for row in (await body("/strategies"))["strategies"]}
    assert rows["captaincy"]["verdict"]["summary"].startswith("Your GW11 captain Haaland")
    for path in ("captaincy", "minileague?league_id=9001"):
        detail = await body(f"/strategies/{path}")
        for facts in (detail["facts"], detail["squad_facts"]):
            assert (facts["squad_as_of_gameweek"], facts["squad_from_gameweek"]) == (G, S)


async def test_my_players_are_those_of_the_squad_given_back(served: None) -> None:
    kept, borrowed = await body(f"/players/{ALYSSON}"), await body(f"/players/{ISAK}")
    assert kept["in_my_squad"] is True
    assert kept["squad_facts"] == AFTER_FREE_HIT["players"][str(ALYSSON)]
    assert (borrowed["in_my_squad"], borrowed["squad_facts"]) == (False, None)
    # The league is the record of the Free Hit gameweek, in which I did field him.
    [league] = borrowed["leagues"]
    assert league["gameweek"] == G
    assert any(owner["is_me"] for owner in league["owners"])


async def test_me_and_the_leagues_stay_the_record_of_the_gameweek(served: None) -> None:
    me = (await get("/me")).json()
    assert "squad_from_gameweek" not in me
    assert (me["squad_as_of_gameweek"], me["entry"]["active_chip"]) == (G, "freehit")
    rows = (await get("/leagues/9001/differentials")).json()["rows"]
    assert not {ALYSSON, ISAK} & {row["element_id"] for row in rows}


async def test_before_the_earlier_squad_is_stored_no_player_is_called_not_mine(
    free_hit: None, session: Session
) -> None:
    mine = delete(GameweekPick).where(
        col(GameweekPick.manager_id) == ME, col(GameweekPick.gameweek) == S
    )
    session.execute(mine)
    session.commit()
    response = await get(f"/players/{ALYSSON}")
    assert_error(response, 503, "data_not_ready", what=f"squad of gameweek {S}")


async def test_a_player_when_the_first_gameweek_of_the_entry_is_not_known(
    free_hit: None, session: Session
) -> None:
    session.execute(update(Manager).values(started_event=None))
    session.commit()
    response = await get(f"/players/{ALYSSON}")
    assert_error(response, 503, "data_not_ready", what=f"squad held after gameweek {G}")


async def test_an_earlier_report_without_the_field_is_about_the_squad_it_was_built_from(
    served: None, session: Session
) -> None:
    """Constructed: this report as if it were the one on the gameweek before, in the old shape."""
    [report] = session.exec(select(Report))
    facts = {k: v for k, v in report.facts.items() if k != "squad_from_gameweek"}
    facts |= {"gameweek": GW - 1, "squad_as_of_gameweek": G - 1}
    row = report.model_dump(exclude={"id"})
    row |= {"gameweek": GW - 1, "squad_as_of_gameweek": G - 1, "facts": facts}
    session.add(Report(**row))
    session.commit()
    response = await get(f"/report?gw={GW - 1}")
    assert response.status_code == 200, response.text
    found = response.json()
    assert (found["squad_as_of_gameweek"], found["squad_from_gameweek"]) == (G - 1, G - 1)
    assert found["facts"]["squad_from_gameweek"] == G - 1
    assert found["facts"]["players"] == report.facts["players"]


async def test_a_report_stored_before_the_field_existed_waits_for_the_next_facts_step(
    served: None, session: Session, db: AsyncSession, now: datetime
) -> None:
    for report in session.exec(select(Report)):
        report.facts = {k: v for k, v in report.facts.items() if k != "squad_from_gameweek"}
        report.facts_hash = "0" * 64
    session.commit()
    for path in ("/report", f"/report?gw={GW}"):
        assert_error(await get(path), 503, "data_not_ready", what=f"report for gameweek {GW}")
    for path in ("/strategies", "/strategies/captaincy"):
        what = f"strategy results for gameweek {GW}"
        assert_error(await get(path), 503, "data_not_ready", what=what)
    player = (await get(f"/players/{ALYSSON}")).json()
    assert (player["in_my_squad"], player["squad_facts"]) == (True, None)

    await facts_step(db, now)
    await body("/report")
    await body("/strategies/captaincy")
