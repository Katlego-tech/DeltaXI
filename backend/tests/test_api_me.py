"""GET /api/v1/me on the constructed squad of the report design.

Manager-level numbers are synthetic and the leagues invented, as in `fixtures/api/me.json`.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import running
from league_example import (
    NoFplCalls,
    add_league_run,
    add_mini_league,
    add_standings,
    assert_envelope,
    assert_error,
    get,
    p95_ms,
)
from sqlalchemy import delete
from sqlmodel import Session, col, select
from test_api_report import (
    HOUR,
    add_run,
    assert_json_types,
    iso,
    set_deadlines,
    store_squad,
)
from test_api_report import now as now  # a fixture
from test_report_facts import GW, ME, G

from app.api.me import MeResponse
from app.main import create_app
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Gameweek,
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    Manager,
    ManagerGameweek,
    MiniLeague,
    PlayerGameweekSnapshot,
    RunKind,
    RunStatus,
)

EXAMPLE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/api/me.json").read_text("utf-8")
)
NAMES = {
    900: "Invented league 900",
    9100: "Invented public league",
    9200: "Invented large league",
}
MY_STANDING = [{"manager_id": ME, "rank": 1, "total": 640}]


def add_leagues(session: Session) -> None:
    """The three leagues of the example. Only league 900 has been ingested."""
    add_mini_league(session, 9100, size=250000, eligibility=LeagueEligibility.skipped_public)
    add_mini_league(session, 9200, size=215, eligibility=LeagueEligibility.skipped_size)
    add_mini_league(session, 900)
    for league in session.exec(select(MiniLeague)):
        league.name = NAMES[league.id]
    session.commit()
    add_standings(session, MY_STANDING)
    add_league_run(session)


@pytest.fixture
def squad(environment: pytest.MonkeyPatch, session: Session, now: datetime) -> Session:
    """The example, stored. Its entry run finished three hours ago."""
    store_squad(session, now)
    manager = session.get_one(Manager, ME)
    manager.entry_name, manager.player_name = "Synthetic entry", "Synthetic manager"
    row = session.get_one(ManagerGameweek, (ME, G))
    row.points, row.total_points = 54, 640
    row.event_transfers, row.points_on_bench = 1, 3
    session.commit()
    add_leagues(session)
    return session


async def me(**options: Any) -> dict[str, Any]:
    response = await get("/me", **options)
    assert response.status_code == 200
    assert_envelope(response.json())
    return response.json()


def deadline(session: Session, gameweek: int) -> str:
    session.expire_all()
    return iso(session.get_one(Gameweek, gameweek).deadline_time.astimezone(UTC))


# --- The response ---


def test_design_example_round_trips() -> None:
    response = MeResponse.model_validate(EXAMPLE)
    assert response.model_dump(mode="json") == EXAMPLE
    assert_json_types(response, EXAMPLE)


async def test_the_stored_squad_is_served_as_the_design_example(
    squad: Session, now: datetime
) -> None:
    body = await me()
    assert body == EXAMPLE | {
        "generated_at": iso(now - 3 * HOUR),
        "next_deadline_time": deadline(squad, GW),
    }
    assert_json_types(MeResponse.model_validate(body), body)


async def test_the_stored_lineup_is_served_as_it_is(squad: Session) -> None:
    """Whatever the ingestion stored, even what no rule would derive."""
    pick = squad.get_one(GameweekPick, (ME, G, 411))
    pick.multiplier = 0
    squad.commit()
    served = {pick["element_id"]: pick for pick in (await me())["picks"]}
    assert (served[411]["squad_slot"], served[411]["multiplier"]) == (11, 0)
    assert served[411]["is_captain"] is True


async def test_prices_and_news_come_from_the_newest_snapshot(squad: Session) -> None:
    newest = squad.get_one(PlayerGameweekSnapshot, (411, GW))
    squad.add(
        PlayerGameweekSnapshot(
            **newest.model_dump() | {"gameweek": G, "now_cost": 150, "news": "n"}
        )
    )
    squad.commit()

    async def haaland() -> tuple[int, str]:
        (pick,) = [pick for pick in (await me())["picks"] if pick["element_id"] == 411]
        return pick["now_cost"], pick["news"]

    assert await haaland() == (157, "")
    squad.delete(newest)
    squad.commit()
    assert await haaland() == (150, "n")  # no player data for the next gameweek yet


async def test_chips(squad: Session, now: datetime) -> None:
    plays = [(ChipName.bboost, 9), (ChipName.wildcard, 4), (ChipName.triple_captain, G)]
    squad.add_all(
        ChipPlay(manager_id=ME, name=name, gameweek=gameweek, played_at=now - HOUR)
        for name, gameweek in plays
    )
    squad.get_one(ManagerGameweek, (ME, G)).active_chip = ChipName.triple_captain
    squad.commit()
    body = await me()
    assert body["entry"]["active_chip"] == "3xc"
    assert body["chips_available"] == ["freehit"]
    assert body["chips_played"] == [
        {"name": "wildcard", "gameweek": 4, "played_at": iso(now - HOUR)},
        {"name": "bboost", "gameweek": 9, "played_at": iso(now - HOUR)},
        {"name": "3xc", "gameweek": G, "played_at": iso(now - HOUR)},
    ]


async def test_the_rows_of_another_manager_are_left_out(squad: Session, now: datetime) -> None:
    before = await me()
    squad.add(Manager(id=2, entry_name="Rival", player_name="R", is_me=False, updated_at=now))
    squad.commit()
    squad.add(
        GameweekPick(
            manager_id=2,
            gameweek=G,
            element_id=411,
            position=1,
            multiplier=3,
            is_captain=True,
            is_vice_captain=False,
        )
    )
    squad.add(ChipPlay(manager_id=2, name=ChipName.wildcard, gameweek=4, played_at=now))
    squad.commit()
    after = await me()
    for name in ("picks", "chips_played", "chips_available"):
        assert after[name] == before[name]


async def test_leagues_are_ordered_and_counted(squad: Session) -> None:
    add_mini_league(squad, 800, size=100)  # eligible, no data yet
    add_mini_league(squad, 9150, size=101, eligibility=LeagueEligibility.skipped_size)
    add_league_run(squad, RunStatus.complete, league_id=800, gameweek=G - 1)
    add_league_run(squad, RunStatus.running, league_id=800)
    add_league_run(squad, RunStatus.failed, league_id=800)
    add_mini_league(squad, 850, size=10)
    add_standings(squad, MY_STANDING, league_id=850)
    add_league_run(squad, RunStatus.partial, league_id=850)
    add_league_run(squad, RunStatus.complete, league_id=9200)  # it grew past the cap since
    leagues = (await me())["leagues"]
    assert [(league["league_id"], league["analysed"]) for league in leagues["leagues"]] == [
        (800, False),
        (850, True),
        (900, True),
        (9150, False),
        (9200, False),
        (9100, False),
    ]
    assert leagues["eligible_count"] == 3
    assert (leagues["skipped_size_count"], leagues["skipped_public_count"]) == (2, 1)


async def test_the_cap_in_effect_is_named(environment: pytest.MonkeyPatch, squad: Session) -> None:
    environment.setenv("DELTAXI_LEAGUE_SIZE_CAP", "150")
    leagues = (await me())["leagues"]
    assert leagues["size_cap"] == 150
    assert leagues["leagues"][1]["skip_reason"] == "skipped — 215 entries exceeds the cap of 150"


async def test_without_leagues_the_summary_is_empty(squad: Session) -> None:
    squad.execute(delete(MiniLeague).where(col(MiniLeague.id) != 900))
    squad.commit()
    summary = (await me())["leagues"]
    assert [league["league_id"] for league in summary["leagues"]] == [900]
    assert (summary["skipped_size_count"], summary["skipped_public_count"]) == (0, 0)


async def test_after_the_last_deadline_there_is_no_next_gameweek(
    squad: Session, now: datetime
) -> None:
    set_deadlines(squad, now, passed=38)
    body = await me()
    assert (body["next_gameweek"], body["next_deadline_time"]) == (None, None)
    assert body["chips_available"] == []
    assert len(body["picks"]) == 15


async def test_no_request_reaches_fpl(squad: Session) -> None:
    app = create_app()
    app.state.fpl_client = NoFplCalls()
    async with running(app) as client:
        assert (await client.get("/api/v1/me")).status_code == 200


async def test_p95_is_under_200_ms(squad: Session) -> None:
    p95 = await p95_ms("/me")
    print(f"me p95: {p95:.1f} ms")
    assert p95 < 200


# --- Stale ---


async def stale_of(**options: Any) -> tuple[str, str, str | None]:
    body = await me(**options)
    assert (body["status"], body["partial"]) == ("stale", None)
    stale = body["stale"]
    age = datetime.now(UTC) - datetime.fromisoformat(stale["since"])
    assert 0 <= age.total_seconds() - stale["age_seconds"] < 5
    return stale["reason"], stale["since"], stale["last_error"]


async def test_upstream_down_is_stale(squad: Session, now: datetime) -> None:
    assert await stale_of(upstream_down=True) == ("upstream_down", iso(now - 3 * HOUR), None)


async def test_a_failed_entry_refresh_is_stale(squad: Session, now: datetime) -> None:
    add_run(squad, now, status=RunStatus.failed, error="FPL is down")
    assert await stale_of() == ("refresh_failed", iso(now - 3 * HOUR), "FPL is down")


async def test_a_failed_reference_refresh_does_not_concern_the_squad(
    squad: Session, now: datetime
) -> None:
    add_run(squad, now, kind=RunKind.reference, target_id=None, status=RunStatus.failed, error="x")
    assert (await me())["status"] == "complete"


@pytest.mark.parametrize(("hours", "status"), [(23, "complete"), (25, "stale")])
async def test_player_data_older_than_a_day_is_overdue(
    environment: pytest.MonkeyPatch, session: Session, now: datetime, hours: int, status: str
) -> None:
    store_squad(session, now, reference_age=hours * HOUR)
    body = await me()
    assert body["status"] == status
    if status == "stale":
        assert await stale_of() == ("refresh_overdue", iso(now - 3 * HOUR), None)


async def test_after_a_deadline_the_last_squad_waits_for_the_new_one(
    squad: Session, now: datetime
) -> None:
    set_deadlines(squad, now, passed=GW)
    add_run(squad, now, gameweek=GW, status=RunStatus.failed, error="picks are not available")
    assert await stale_of() == ("awaiting_ingest", iso(now - 3 * HOUR), None)
    body = await me()
    assert (body["gameweek"], body["squad_as_of_gameweek"]) == (G, G)
    # The deadline that has passed is not the next one.
    assert (body["next_gameweek"], body["next_deadline_time"]) == (GW + 1, deadline(squad, GW + 1))
    assert body["picks"] == EXAMPLE["picks"]
    assert body["leagues"] == EXAMPLE["leagues"]


async def test_chips_are_those_of_the_next_gameweek(squad: Session, now: datetime) -> None:
    """Waiting for the squad of gameweek 19, the chips are the ones of the second half."""
    set_deadlines(squad, now, passed=19)
    assert [w.name for w in squad.exec(select(ChipWindow)) if w.start_event == 20] == ["wildcard"]
    assert (await me())["chips_available"] == ["wildcard"]


# --- Errors ---


async def test_season_start_has_no_squad(squad: Session, now: datetime) -> None:
    set_deadlines(squad, now, passed=0)
    assert_error(
        await get("/me"),
        404,
        "no_squad_yet",
        reason="season_not_started",
        last_error=None,
        next_deadline_time=deadline(squad, 1),
    )


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (None, "entry_not_ingested"),
        ("FPL is down", "entry_not_ingested"),
        ("FPL has no entry 1", "entry_not_found"),
    ],
)
async def test_an_entry_that_was_never_ingested(
    squad: Session, now: datetime, error: str | None, reason: str
) -> None:
    squad.execute(delete(IngestionRun).where(col(IngestionRun.kind) == RunKind.entry))
    squad.commit()
    if error is not None:
        add_run(squad, now, status=RunStatus.failed, error=error)
    assert_error(
        await get("/me"),
        404,
        "no_squad_yet",
        reason=reason,
        last_error=error,
        next_deadline_time=deadline(squad, GW),
    )


async def test_a_player_without_any_snapshot_is_named(squad: Session) -> None:
    squad.execute(delete(PlayerGameweekSnapshot).where(col(PlayerGameweekSnapshot.player_id) == 1))
    squad.commit()
    assert_error(await get("/me"), 503, "data_incomplete", missing="snapshot of player 1")


async def test_the_database_is_down(environment: pytest.MonkeyPatch) -> None:
    # Port 1 is privileged and unused, so connecting to it is refused at once.
    environment.setenv("DELTAXI_DATABASE_URL", "postgresql+psycopg://127.0.0.1:1/x")
    assert_error(await get("/me"), 503, "db_unavailable")
