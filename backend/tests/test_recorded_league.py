"""The league endpoints on a real league: 80 entries recorded from FPL, names pseudonymised."""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from league_example import (
    add_league_run,
    add_managers,
    add_mini_league,
    add_picks,
    add_standings,
    get,
)
from sqlmodel import Session
from test_health import add_gameweek
from test_metrics import squad

from app.metrics import league_metrics
from app.models import Player, Position, Team

RECORDED = Path(__file__).parent / "fixtures/fpl"
LEAGUE_ID = 1338122
GAMEWEEK = 15


def recorded(name: str) -> Any:
    return json.loads((RECORDED / f"{name}.json").read_text())


ME: int = recorded("manifest")["entry"]
STANDINGS = [
    row
    for page in (1, 2)
    for row in recorded(f"standings_{LEAGUE_ID}_p{page}")["standings"]["results"]
]
PICKS = {
    row["entry"]: [
        [pick["element"], pick["multiplier"]]
        for pick in sorted(
            recorded(f"picks_{row['entry']}_gw{GAMEWEEK}")["picks"], key=lambda p: p["position"]
        )
    ]
    for row in STANDINGS
}


@pytest.fixture
def stored(environment: pytest.MonkeyPatch, session: Session) -> None:
    bootstrap = recorded("bootstrap-static")
    now = datetime.now(UTC)
    session.add_all(
        Team(id=team["id"], name=team["name"], short_name=team["short_name"], updated_at=now)
        for team in bootstrap["teams"]
    )
    session.commit()
    session.add_all(
        Player(
            id=player["id"],
            web_name=player["web_name"],
            first_name=player["first_name"],
            second_name=player["second_name"],
            team_id=player["team"],
            position=Position(player["element_type"]),
            removed=player["removed"],
            updated_at=now,
        )
        for player in bootstrap["elements"]
    )
    session.commit()
    add_gameweek(session, GAMEWEEK, now - timedelta(days=1))
    names = {row["entry"]: (row["entry_name"], row["player_name"]) for row in STANDINGS}
    add_managers(session, names, ME)
    add_mini_league(session, LEAGUE_ID, size=len(STANDINGS))
    standings = [
        {"manager_id": row["entry"], "rank": row["rank"], "total": row["total"]}
        for row in STANDINGS
    ]
    add_standings(session, standings, league_id=LEAGUE_ID, gameweek=GAMEWEEK)
    add_picks(session, {str(m): slots for m, slots in PICKS.items()}, gameweek=GAMEWEEK)
    add_league_run(session, league_id=LEAGUE_ID, gameweek=GAMEWEEK)


async def test_the_overview_matches_the_metrics_run_directly(stored: None) -> None:
    rows = [row for manager, slots in PICKS.items() for row in squad(manager, slots)]
    direct = league_metrics(
        LEAGUE_ID, GAMEWEEK, rows, ME, list(PICKS), datetime.now(UTC)
    ).model_dump(mode="json")

    body = (await get(f"/leagues/{LEAGUE_ID}/overview")).json()

    assert (body["status"], body["n_entries"]) == ("complete", 80)
    for part in ("assets", "rank_threat"):
        served = [{field: row[field] for field in direct["assets"][0]} for row in body[part]]
        assert served == direct[part]


async def test_effective_ownership_matches_an_independent_count(stored: None) -> None:
    total: Counter[int] = Counter()
    for slots in PICKS.values():
        total.update({element: multiplier for element, multiplier in slots})

    body = (await get(f"/leagues/{LEAGUE_ID}/overview")).json()

    assert {row["element_id"] for row in body["assets"]} == set(total)
    for row in body["assets"]:
        exact = Fraction(100 * total[row["element_id"]], len(PICKS))
        assert abs(Fraction(row["ml_eo_pct"]) - exact) <= Fraction(1, 200)


async def test_the_differentials_are_the_symmetric_difference(stored: None) -> None:
    leader = STANDINGS[0]["entry"]
    mine, theirs = ({(e, m) for e, m in PICKS[manager] if m} for manager in (ME, leader))
    differing = {element for element, _ in mine ^ theirs}
    assert differing

    body = (await get(f"/leagues/{LEAGUE_ID}/differentials")).json()

    assert (body["rival_manager_id"], body["compared_against"]) == (leader, "leader")
    assert {row["element_id"] for row in body["rows"]} == differing
    for row in body["rows"]:
        element = row["element_id"]
        assert row["delta"] == dict(mine).get(element, 0) - dict(theirs).get(element, 0)
