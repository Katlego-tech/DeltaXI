"""GET /api/v1/leagues, on the invented league 900 of the metrics design and two skipped ones."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import running
from league_example import (
    GAMEWEEK,
    LEAGUE_ID,
    RUN_FINISHED,
    NoFplCalls,
    add_league_run,
    add_mini_league,
    add_standings,
    assert_envelope,
    assert_error,
    assert_json_types,
    get,
    p95_ms,
    store_example,
    store_full_size_league,
)
from sqlalchemy import delete, update
from sqlmodel import Session, col, select
from test_health import add_gameweek
from test_metrics import ME

from app.api.leagues import LeaguesResponse
from app.main import create_app
from app.models import (
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    MiniLeague,
    RunKind,
    RunStatus,
)

EXAMPLE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/api/leagues.json").read_text("utf-8")
)
RUN_ID = uuid.UUID(EXAMPLE["leagues"][0]["last_run"]["run_id"])
SQUAD_STORED = datetime(2026, 11, 29, 19, 49, 30, tzinfo=UTC)
NOT_ANALYSED = {
    "analysed": False,
    "metrics_status": None,
    "n_entries": None,
    "expected_entries": None,
    "my_rank": None,
    "my_total": None,
}


def add_run(session: Session, finished_at: datetime, **columns: Any) -> None:
    values = {
        "kind": RunKind.entry,
        "target_id": ME,
        "gameweek": GAMEWEEK,
        "status": RunStatus.complete,
        "started_at": finished_at - timedelta(seconds=5),
        "finished_at": finished_at,
        **columns,
    }
    session.add(IngestionRun(**values))
    session.commit()


def add_reference_run(session: Session, age: timedelta = timedelta(hours=1)) -> None:
    finished = datetime.now(UTC).replace(microsecond=0) - age
    add_run(session, finished, kind=RunKind.reference, target_id=None, gameweek=None)


@pytest.fixture
def leagues(environment: pytest.MonkeyPatch, session: Session) -> Session:
    """The design example, stored."""
    store_example(session)
    session.execute(delete(IngestionRun))
    add_run(
        session,
        RUN_FINISHED,
        id=RUN_ID,
        kind=RunKind.league,
        target_id=LEAGUE_ID,
        started_at=RUN_FINISHED - timedelta(seconds=30),
    )
    add_run(session, SQUAD_STORED)
    add_reference_run(session)
    add_mini_league(session, 9100, size=250000, eligibility=LeagueEligibility.skipped_public)
    add_mini_league(session, 9200, size=215, eligibility=LeagueEligibility.skipped_size)
    session.get_one(MiniLeague, 9100).name = "Invented public league"
    session.get_one(MiniLeague, 9200).name = "Invented large league"
    session.commit()
    return session


async def body_of(**options: Any) -> dict[str, Any]:
    response = await get("/leagues", **options)
    assert response.status_code == 200
    assert_envelope(response.json())
    return response.json()


async def item(league_id: int = LEAGUE_ID) -> dict[str, Any]:
    [found] = [x for x in (await body_of())["leagues"] if x["league_id"] == league_id]
    return found


# --- The response ---


def test_design_example_round_trips() -> None:
    response = LeaguesResponse.model_validate(EXAMPLE)
    assert response.model_dump(mode="json") == EXAMPLE
    assert_json_types(response, EXAMPLE)


async def test_the_design_example_is_served(leagues: Session) -> None:
    assert await body_of() == EXAMPLE


async def test_an_eligible_league_without_a_run_is_not_analysed(leagues: Session) -> None:
    add_mini_league(leagues, 901, size=10)
    found = await item(901)
    assert found.items() >= NOT_ANALYSED.items()
    assert (found["skip_reason"], found["ingested_gameweek"], found["last_run"]) == (None,) * 3
    order = [league["league_id"] for league in (await body_of())["leagues"]]
    assert order == [900, 901, 9200, 9100]


async def test_a_partial_league_makes_the_list_partial(leagues: Session) -> None:
    add_standings(leagues, [{"manager_id": 105, "rank": 5, "total": 600}])
    run = leagues.get_one(IngestionRun, RUN_ID)
    run.status, run.failed_entry_ids = RunStatus.partial, [105]
    leagues.commit()
    body = await body_of()
    assert body["status"] == "partial"
    assert body["partial"] == {
        "leagues": [
            {
                "league_id": 900,
                "n_entries": 4,
                "expected_entries": 5,
                "missing_entry_ids": [105],
                "missing_count": 1,
            }
        ]
    }
    [league, *_] = body["leagues"]
    assert (league["analysed"], league["metrics_status"]) == (True, "partial")
    assert (league["n_entries"], league["expected_entries"]) == (4, 5)
    assert league["last_run"]["failed_entry_ids"] == [105]


# --- The settled invariants ---


@pytest.mark.parametrize("status", [RunStatus.running, RunStatus.failed])
async def test_standings_without_a_finished_run_are_not_analysed(
    leagues: Session, status: RunStatus
) -> None:
    leagues.get_one(IngestionRun, RUN_ID).status = status
    leagues.commit()
    found = await item()
    assert found.items() >= NOT_ANALYSED.items()
    assert found["ingested_gameweek"] is None
    assert found["last_run"]["status"] == status


async def test_last_weeks_analysis_is_named_but_not_counted(leagues: Session) -> None:
    add_gameweek(leagues, GAMEWEEK - 1, datetime.now(UTC) - timedelta(days=8))
    add_standings(leagues, [{"manager_id": ME, "rank": 1, "total": 600}], gameweek=GAMEWEEK - 1)
    leagues.get_one(IngestionRun, RUN_ID).gameweek = GAMEWEEK - 1
    leagues.commit()
    found = await item()
    assert found.items() >= NOT_ANALYSED.items()
    assert found["ingested_gameweek"] == GAMEWEEK - 1


async def test_a_newer_failure_shows_in_last_run_only(leagues: Session) -> None:
    add_league_run(
        leagues,
        RunStatus.failed,
        RUN_FINISHED + timedelta(hours=1),
        gameweek=GAMEWEEK - 1,
        error="FPL is down",
    )
    body = await body_of()
    assert (body["status"], body["stale"]) == ("complete", None)
    [league, *_] = body["leagues"]
    assert (league["analysed"], league["ingested_gameweek"]) == (True, GAMEWEEK)
    assert league["metrics_status"] == "complete"
    run = league["last_run"]
    assert (run["status"], run["gameweek"], run["error"]) == ("failed", 11, "FPL is down")


async def test_without_my_standing_row_the_rest_is_still_there(leagues: Session) -> None:
    leagues.execute(delete(LeagueEntry).where(col(LeagueEntry.manager_id) == ME))
    leagues.commit()
    found = await item()
    assert (found["analysed"], found["metrics_status"]) == (True, "complete")
    assert (found["n_entries"], found["expected_entries"]) == (3, 3)
    assert (found["my_rank"], found["my_total"]) == (None, None)


async def test_a_league_skipped_after_a_run_carries_no_analysis(leagues: Session) -> None:
    league = leagues.get_one(MiniLeague, LEAGUE_ID)
    league.eligibility, league.size = LeagueEligibility.skipped_size, 101
    leagues.commit()
    found = await item()
    assert found.items() >= NOT_ANALYSED.items()
    assert (found["last_run"], found["ingested_gameweek"]) == (None, None)
    assert found["skip_reason"] == "skipped — 101 entries exceeds the cap of 100"


async def test_the_standings_of_another_gameweek_or_league_do_not_count(leagues: Session) -> None:
    add_gameweek(leagues, GAMEWEEK - 1, datetime.now(UTC) - timedelta(days=8))
    add_mini_league(leagues, 901, size=4)
    add_league_run(leagues, league_id=901)  # its standings were empty
    leagues.execute(
        update(LeagueEntry)
        .where(col(LeagueEntry.league_id) == LEAGUE_ID)
        .values(gameweek=GAMEWEEK - 1)
    )
    leagues.commit()
    add_league_run(leagues, gameweek=GAMEWEEK - 1)
    # A third league does have standings for this gameweek: they are not 901's.
    add_mini_league(leagues, 902, size=1)
    add_standings(leagues, [{"manager_id": ME, "rank": 1, "total": 690}], league_id=902)
    add_league_run(leagues, league_id=902)
    for league_id, ingested in ((901, None), (LEAGUE_ID, GAMEWEEK - 1)):
        found = await item(league_id)
        assert found.items() >= NOT_ANALYSED.items()
        assert found["ingested_gameweek"] == ingested
    assert (await item(902))["ingested_gameweek"] == GAMEWEEK


# --- Stale ---


async def test_upstream_down_is_stale(leagues: Session) -> None:
    stale = (await body_of(upstream_down=True))["stale"]
    assert (stale["reason"], stale["since"]) == ("upstream_down", EXAMPLE["generated_at"])


async def test_a_failed_entry_refresh_is_stale(leagues: Session) -> None:
    add_run(leagues, RUN_FINISHED, status=RunStatus.failed, error="FPL is down")
    stale = (await body_of())["stale"]
    assert (stale["reason"], stale["last_error"]) == ("refresh_failed", "FPL is down")


async def test_player_data_older_than_a_day_is_overdue(leagues: Session) -> None:
    leagues.execute(delete(IngestionRun).where(col(IngestionRun.kind) == RunKind.reference))
    add_reference_run(leagues, timedelta(hours=25))
    assert (await body_of())["stale"]["reason"] == "refresh_overdue"


async def test_after_a_deadline_the_last_list_waits_for_the_new_squad(leagues: Session) -> None:
    add_gameweek(leagues, GAMEWEEK + 2, datetime.now(UTC) - timedelta(hours=1))
    body = await body_of()
    assert body["stale"]["reason"] == "awaiting_ingest"
    assert body["gameweek"] == GAMEWEEK
    assert body["leagues"] == EXAMPLE["leagues"]


# --- Errors and limits ---


async def test_before_the_first_squad_there_is_no_list(leagues: Session) -> None:
    leagues.execute(delete(IngestionRun).where(col(IngestionRun.kind) == RunKind.entry))
    leagues.commit()
    response = await get("/leagues")
    details = response.json()["error"]["details"]
    assert details["reason"] == "entry_not_ingested"
    assert_error(response, 404, "no_squad_yet", **details)


async def test_the_database_is_down(environment: pytest.MonkeyPatch) -> None:
    # Port 1 is privileged and unused, so connecting to it is refused at once.
    environment.setenv("DELTAXI_DATABASE_URL", "postgresql+psycopg://127.0.0.1:1/x")
    assert_error(await get("/leagues"), 503, "db_unavailable")


async def test_no_request_reaches_fpl(leagues: Session) -> None:
    app = create_app()
    app.state.fpl_client = NoFplCalls()
    async with running(app) as client:
        assert (await client.get("/api/v1/leagues")).status_code == 200


async def test_p95_with_ten_full_leagues_is_under_200_ms(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_full_size_league(session)
    add_run(session, SQUAD_STORED)
    rows = session.exec(select(LeagueEntry)).all()
    standings = [{"manager_id": r.manager_id, "rank": r.rank, "total": r.total} for r in rows]
    for league_id in range(901, 910):
        add_mini_league(session, league_id, size=100)
        add_standings(session, standings, league_id=league_id)
        add_league_run(session, league_id=league_id)
    p95 = await p95_ms("/leagues")
    print(f"leagues p95: {p95:.1f} ms")
    assert p95 < 200
