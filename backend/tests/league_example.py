"""Stores a league in the test database, and the checks every league response must pass.

INVENTED DATA: league 900, its entries and its players come from `test_metrics.LEAGUE`.
"""

import asyncio
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from conftest import running
from pydantic import BaseModel
from sqlmodel import Session
from test_health import add_gameweek
from test_metrics import LEAGUE, ME

from app.freshness import read_upstream_down
from app.main import create_app
from app.models import (
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    MiniLeague,
    Player,
    Position,
    RunKind,
    RunStatus,
    Team,
)
from scripts.bench_api import LIMIT_MS, percentile

LEAGUE_ID: int = LEAGUE["league_id"]
GAMEWEEK: int = LEAGUE["gameweek"]
RUN_FINISHED = datetime(2026, 11, 29, 19, 51, 10, tzinfo=UTC)
# Port 1 is privileged and unused, so connecting to it is refused at once.
REFUSED_REDIS = "redis://127.0.0.1:1/0"
PAUSE_SECONDS = 2.0

Slots = Sequence[Sequence[int]]  # [element_id, multiplier] in slot order


def add_league_run(
    session: Session,
    status: RunStatus = RunStatus.complete,
    finished_at: datetime = RUN_FINISHED,
    *,
    league_id: int = LEAGUE_ID,
    gameweek: int = GAMEWEEK,
    error: str | None = None,
) -> None:
    session.add(
        IngestionRun(
            kind=RunKind.league,
            target_id=league_id,
            gameweek=gameweek,
            status=status,
            started_at=finished_at - timedelta(seconds=30),
            finished_at=finished_at,
            error=error,
        )
    )
    session.commit()


def add_players(session: Session, picks: Mapping[str, Slots]) -> None:
    """The invented players P01, P02, ... behind `picks`, all midfielders of one invented team."""
    session.add(Team(id=1, name="Invented team", short_name="INV", updated_at=RUN_FINISHED))
    session.commit()
    session.add_all(
        Player(
            id=element,
            web_name=f"P{element - 9000:02}",
            first_name="Invented",
            second_name=f"Player {element - 9000}",
            team_id=1,
            position=Position.MID,
            removed=False,
            updated_at=RUN_FINISHED,
        )
        for element in {element for slots in picks.values() for element, _ in slots}
    )
    session.commit()


def add_managers(session: Session, managers: Mapping[int, tuple[str, str]], me: int) -> None:
    """`managers` maps an entry id to its entry name and player name."""
    session.add_all(
        Manager(
            id=manager,
            entry_name=entry_name,
            player_name=player_name,
            is_me=manager == me,
            started_event=1,
            updated_at=RUN_FINISHED,
        )
        for manager, (entry_name, player_name) in managers.items()
    )
    session.commit()


def add_mini_league(
    session: Session,
    league_id: int = LEAGUE_ID,
    *,
    size: int = 4,
    eligibility: LeagueEligibility = LeagueEligibility.eligible,
) -> None:
    session.add(
        MiniLeague(
            id=league_id,
            name=f"Invented league {league_id}",
            league_type="s" if eligibility is LeagueEligibility.skipped_public else "x",
            size=size,
            eligibility=eligibility,
            discovered_at=RUN_FINISHED,
        )
    )
    session.commit()


def add_standings(
    session: Session,
    standings: Sequence[Mapping[str, int]],
    *,
    league_id: int = LEAGUE_ID,
    gameweek: int = GAMEWEEK,
) -> None:
    session.add_all(
        LeagueEntry(
            league_id=league_id,
            gameweek=gameweek,
            manager_id=row["manager_id"],
            rank=row["rank"],
            last_rank=row["rank"],
            total=row["total"],
            event_total=0,
        )
        for row in standings
    )
    session.commit()


def add_picks(session: Session, picks: Mapping[str, Slots], *, gameweek: int = GAMEWEEK) -> None:
    session.add_all(
        GameweekPick(
            manager_id=int(manager),
            gameweek=gameweek,
            element_id=element,
            position=slot,
            multiplier=multiplier,
            is_captain=multiplier > 1,
            is_vice_captain=False,
        )
        for manager, slots in picks.items()
        for slot, (element, multiplier) in enumerate(slots, start=1)
    )
    session.commit()


def store_example(
    session: Session,
    *,
    standings: Sequence[Mapping[str, int]] = LEAGUE["standings"],
    without_picks: Sequence[int] = (),
) -> None:
    """League 900 after its run for gameweek 12, with nothing stored for gameweek 13."""
    today = datetime.now(UTC).replace(microsecond=0)
    add_gameweek(session, GAMEWEEK, today - timedelta(days=1))
    add_gameweek(session, GAMEWEEK + 1, today + timedelta(days=6))
    add_players(session, LEAGUE["picks"])
    letters = {101: "A", 102: "B", 103: "C", 104: "D", 105: "E"}
    names = {m: (f"Invented entry {x}", f"Invented manager {x}") for m, x in letters.items()}
    add_managers(session, names, ME)
    add_mini_league(session)
    add_standings(session, standings)
    stored = {m: slots for m, slots in LEAGUE["picks"].items() if int(m) not in without_picks}
    add_picks(session, stored)
    add_league_run(session)


async def get(path: str, *, upstream_down: bool = False) -> httpx.Response:
    app = create_app()
    app.dependency_overrides[read_upstream_down] = lambda: upstream_down
    async with running(app) as client:
        return await client.get(f"/api/v1{path}")


def assert_error(response: httpx.Response, status: int, code: str, **details: Any) -> str:
    """The body is exactly the error shape with this code and details. Returns the message."""
    error = response.json()["error"]
    assert response.status_code == status
    assert response.json() == {
        "error": {"code": code, "message": error["message"], "details": details}
    }
    return error["message"]


def assert_envelope(body: Mapping[str, Any]) -> None:
    assert {"gameweek", "status", "partial", "stale"} <= set(body)
    assert ("generated_at" in body) != ("computed_at" in body)
    if body["status"] == "complete":
        assert body["partial"] is None
        assert body["stale"] is None
    if body["partial"] is not None:
        assert body["status"] != "complete"


def assert_json_types(value: Any, dumped: Any) -> None:
    """Decimals are strings with 2 decimals and integers are numbers, by type at every depth."""
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            assert_json_types(getattr(value, name), dumped[name])
    elif isinstance(value, list):
        for item, dumped_item in zip(value, dumped, strict=True):
            assert_json_types(item, dumped_item)
    elif isinstance(value, Decimal):
        assert dumped == f"{value:.2f}"
    elif isinstance(value, Position):
        assert dumped == value.name
    elif isinstance(value, int):
        assert type(dumped) is type(value)
    assert not isinstance(dumped, float)


class NoFplCalls:
    """An FPL client that may only be asked whether FPL is up."""

    upstream_down = False

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"a request used the FPL client: {name}")


async def p95_ms(path: str) -> float:
    """The 95th percentile time of 200 successful requests, one after another."""
    times: list[float] = []
    async with running(create_app()) as client:
        for _ in range(200):
            response = await client.get(f"/api/v1{path}")
            assert response.status_code == 200
            times.append(response.elapsed.total_seconds() * 1000)
    return percentile(times, 95)


async def assert_p95_under_limit(path: str) -> None:
    """A run over the limit is measured once more, after a pause.

    Other work on the machine can slow one run down. A slow route is over the limit both times.
    """
    runs = [await p95_ms(path)]
    if runs[0] >= LIMIT_MS:
        await asyncio.sleep(PAUSE_SECONDS)
        runs.append(await p95_ms(path))
    measured = f"{path} p95: {', '.join(f'{run:.1f} ms' for run in runs)}"
    print(measured)
    assert runs[-1] < LIMIT_MS, measured


def store_full_size_league(session: Session) -> None:
    """A league at the default size cap of 100: the example's four squads, repeated."""
    squads = list(LEAGUE["picks"].values())
    managers = range(101, 201)
    today = datetime.now(UTC)
    add_gameweek(session, GAMEWEEK, today - timedelta(days=1))
    add_players(session, LEAGUE["picks"])
    add_managers(session, {m: (f"Invented entry {m}", f"Invented {m}") for m in managers}, ME)
    add_mini_league(session, size=len(managers))
    # The highest id leads, so I (the lowest) am compared with somebody else.
    add_standings(session, [{"manager_id": m, "rank": 201 - m, "total": 500 + m} for m in managers])
    add_picks(session, {str(m): squads[(m - 101) % 4] for m in managers})
    add_league_run(session)
