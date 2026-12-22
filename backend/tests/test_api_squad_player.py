"""GET /leagues/{id}/entries/{entry_id}/squad and GET /players/{element_id}.

`fixtures/api/league-entry-squad.json` and `player-leagues.json` are INVENTED (league 900, see
`test_metrics`). `player.json` is a REAL player, in the constructed squad of `test_report_facts`.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from conftest import running
from league_example import (
    GAMEWEEK,
    LEAGUE_ID,
    REFUSED_REDIS,
    RUN_FINISHED,
    NoFplCalls,
    add_league_run,
    add_managers,
    add_mini_league,
    add_standings,
    assert_envelope,
    assert_error,
    get,
    p95_ms,
    store_example,
    store_full_size_league,
)
from redis.asyncio import Redis
from sqlalchemy import Engine, delete, event
from sqlmodel import Session, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from test_api_overview import rebuild
from test_api_report import HOUR, add_run, assert_json_types, iso, refresh, set_deadlines
from test_api_report import now as now  # a fixture
from test_api_report import writer as writer  # a fixture
from test_health import add_gameweek
from test_metrics import LEAGUE, ME
from test_recorded_league import GAMEWEEK as RECORDED_GAMEWEEK
from test_recorded_league import LEAGUE_ID as RECORDED_LEAGUE
from test_recorded_league import ME as RECORDED_ME
from test_recorded_league import PICKS as RECORDED_PICKS
from test_recorded_league import STANDINGS as RECORDED_STANDINGS
from test_recorded_league import recorded
from test_recorded_league import stored as stored  # a fixture
from test_recorded_strategies import snapshot as recorded_snapshot
from test_report_facts import store, worked_rows

from app.api.leagues import RivalSquadResponse
from app.api.players import PlayerLeagueView, PlayerResponse
from app.main import create_app
from app.models import (
    ChipName,
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    Manager,
    ManagerGameweek,
    Player,
    PlayerGameweekSnapshot,
    PlayerStatus,
    RunKind,
    RunStatus,
)

RIVAL = 102
SQUAD = f"/leagues/{LEAGUE_ID}/entries/{RIVAL}/squad"
API_FIXTURES = Path(__file__).parent / "fixtures/api"
P08 = 9008  # owned by all four entries of league 900
P16 = 9016  # the captain of entry 102, not mine
HAALAND = 411


def example(name: str) -> dict[str, Any]:
    return json.loads((API_FIXTURES / f"{name}.json").read_text("utf-8"))


SQUAD_EXAMPLE = example("league-entry-squad")
PLAYER_EXAMPLE = example("player")
LEAGUES_EXAMPLE = example("player-leagues")["leagues"]


def add_manager_gameweek(
    session: Session,
    manager_id: int,
    *,
    gameweek: int = GAMEWEEK,
    active_chip: ChipName | None = None,
) -> None:
    """Only the chip is read; the other columns are required."""
    session.add(
        ManagerGameweek(
            manager_id=manager_id,
            gameweek=gameweek,
            points=0,
            total_points=0,
            bank=0,
            value=0,
            event_transfers=0,
            event_transfers_cost=0,
            points_on_bench=0,
            active_chip=active_chip,
        )
    )
    session.commit()


def store_squads(session: Session, **options: Any) -> None:
    """League 900 with what the squad example adds to it: chips and vice-captains."""
    store_example(session, **options)
    for manager in (ME, RIVAL):
        add_manager_gameweek(session, manager)
    for manager, vice in ((ME, 9010), (RIVAL, 9001)):
        pick = session.get(GameweekPick, (manager, GAMEWEEK, vice))
        if pick is not None:
            pick.is_vice_captain = True
    session.commit()


@contextmanager
def pick_rows_read() -> Iterator[list[int]]:
    """How many rows each query on the picks returned."""
    rows: list[int] = []

    def count(_connection: Any, cursor: Any, statement: str, *_: Any) -> None:
        if "gameweekpick" in statement:
            rows.append(cursor.rowcount)

    event.listen(Engine, "after_cursor_execute", count)
    try:
        yield rows
    finally:
        event.remove(Engine, "after_cursor_execute", count)


def stored_state(session: Session) -> list[Any]:
    session.expire_all()
    tables = (GameweekPick, ManagerGameweek, IngestionRun, PlayerGameweekSnapshot, Manager)
    return [[row.model_dump() for row in session.exec(select(table))] for table in tables]


def assert_invalid(response: Any, param: str, location: str = "path") -> str:
    error = response.json()["error"]
    assert (response.status_code, error["code"]) == (422, "validation_error")
    [problem] = error["details"]["errors"]
    assert (problem["param"], problem["location"]) == (param, location)
    return problem["message"]


# --- The squad comparison ---


def test_squad_example_round_trips() -> None:
    response = RivalSquadResponse.model_validate(SQUAD_EXAMPLE)
    assert response.model_dump(mode="json") == SQUAD_EXAMPLE
    assert_json_types(response, SQUAD_EXAMPLE)


@pytest.mark.parametrize("query", ["", f"?gw={GAMEWEEK}"])
async def test_the_squad_example_is_served(
    environment: pytest.MonkeyPatch, session: Session, query: str
) -> None:
    store_squads(session)
    response = await get(SQUAD + query)
    assert response.status_code == 200
    assert response.json() == SQUAD_EXAMPLE
    assert_envelope(response.json())


async def test_the_chips_are_shown(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    add_manager_gameweek(session, ME, active_chip=ChipName.bboost)
    add_manager_gameweek(session, 103, active_chip=ChipName.triple_captain)

    body = (await get(f"/leagues/{LEAGUE_ID}/entries/103/squad")).json()

    assert (body["me"]["active_chip"], body["rival"]["active_chip"]) == ("bboost", "3xc")
    assert [p["multiplier"] for p in body["rival_picks"] if p["is_captain"]] == [3]


async def test_an_entry_without_picks_elsewhere_does_not_make_it_partial(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_squads(session, without_picks=[104])
    assert (await get(SQUAD)).json() == SQUAD_EXAMPLE


async def test_only_two_squads_are_read(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_squads(session)
    before = stored_state(session)
    with pick_rows_read() as rows:
        assert (await get(SQUAD)).status_code == 200
    assert sorted(rows) == [1, 30]  # is there any data at all, then both squads
    assert stored_state(session) == before  # a GET writes nothing


@pytest.mark.parametrize("path", [SQUAD, f"/players/{P08}"])
async def test_no_request_reaches_fpl(
    environment: pytest.MonkeyPatch, session: Session, path: str
) -> None:
    store_squads(session)
    add_my_squad(session)
    app = create_app()
    app.state.fpl_client = NoFplCalls()
    async with running(app) as client:
        assert (await client.get(f"/api/v1{path}")).status_code == 200


async def test_squad_upstream_down_is_stale(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_squads(session)
    body = (await get(SQUAD, upstream_down=True)).json()
    assert_envelope(body)
    assert (body["status"], body["stale"]["reason"]) == ("stale", "upstream_down")
    assert body["rival_picks"] == SQUAD_EXAMPLE["rival_picks"]


async def test_squad_after_a_failed_refresh_is_stale(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_squads(session)
    add_league_run(session, RunStatus.failed, RUN_FINISHED + HOUR, error="FPL is down")

    body = (await get(SQUAD)).json()

    assert_envelope(body)
    assert body["status"] == "stale"
    assert (body["stale"]["reason"], body["stale"]["last_error"]) == (
        "refresh_failed",
        "FPL is down",
    )
    assert body["stale"]["since"] == body["generated_at"] == iso(RUN_FINISHED)


@pytest.mark.parametrize("league_id", [901, 2**31])
async def test_squad_in_an_unknown_league(environment: pytest.MonkeyPatch, league_id: int) -> None:
    response = await get(f"/leagues/{league_id}/entries/{RIVAL}/squad")
    assert_error(response, 404, "league_not_found", league_id=league_id)


async def test_squad_in_a_skipped_league(environment: pytest.MonkeyPatch, session: Session) -> None:
    add_mini_league(session, 902, size=215, eligibility=LeagueEligibility.skipped_size)
    assert_error(
        await get(f"/leagues/902/entries/{RIVAL}/squad"),
        404,
        "league_skipped",
        league_id=902,
        eligibility="skipped_size",
        size=215,
        size_cap=100,
        skip_reason="skipped — 215 entries exceeds the cap of 100",
    )


async def test_squad_of_a_gameweek_that_is_not_ingested(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_squads(session)
    response = await get(f"{SQUAD}?gw=13")
    message = assert_error(response, 404, "no_league_data", league_id=LEAGUE_ID, gameweek=13)
    assert message == "no data for league 900 gameweek 13"


async def test_standings_without_any_picks_are_no_data(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, without_picks=[101, 102, 103, 104])
    assert_error(await get(SQUAD), 404, "no_league_data", league_id=LEAGUE_ID, gameweek=GAMEWEEK)


@pytest.mark.parametrize("absent_from", ["picks", "standings", "gameweek numbers"])
async def test_my_side_is_missing(
    environment: pytest.MonkeyPatch, session: Session, absent_from: str
) -> None:
    if absent_from == "picks":
        store_squads(session, without_picks=[ME])
    elif absent_from == "standings":
        rivals = [row for row in LEAGUE["standings"] if row["manager_id"] != ME]
        store_squads(session, standings=rivals)
    else:  # whether I played a chip is not known, and `null` would say that I did not
        store_example(session)
        add_manager_gameweek(session, RIVAL)
    # Also for an entry that is not in the league: my own data is checked first.
    for path in (SQUAD, f"/leagues/{LEAGUE_ID}/entries/999/squad"):
        response = await get(path)
        assert_error(
            response,
            404,
            "my_picks_missing",
            league_id=LEAGUE_ID,
            gameweek=GAMEWEEK,
            manager_id=ME,
        )


@pytest.mark.parametrize("entry_id", [105, 999, 2**31, 10**30])
async def test_an_entry_that_is_not_in_the_league(
    environment: pytest.MonkeyPatch, session: Session, entry_id: int
) -> None:
    store_squads(session)  # 105 is a stored manager, but of no league
    assert_error(
        await get(f"/leagues/{LEAGUE_ID}/entries/{entry_id}/squad"),
        404,
        "entry_not_in_league",
        league_id=LEAGUE_ID,
        entry_id=entry_id,
    )


@pytest.mark.parametrize("absent", ["picks", "gameweek numbers"])
async def test_the_rivals_side_is_missing(
    environment: pytest.MonkeyPatch, session: Session, absent: str
) -> None:
    if absent == "picks":
        store_squads(session, without_picks=[RIVAL])
    else:
        store_example(session)
        add_manager_gameweek(session, ME)
    message = assert_error(
        await get(SQUAD),
        409,
        "comparison_target_missing_picks",
        league_id=LEAGUE_ID,
        gameweek=GAMEWEEK,
        entry_id=RIVAL,
        compared_against="entry",
    )
    assert message == (
        "picks for entry 102 are not stored for gameweek 12, so no comparison can be made"
    )


@pytest.mark.parametrize("league_id", [LEAGUE_ID, 901])
async def test_my_own_entry_is_refused_before_anything_else(
    environment: pytest.MonkeyPatch, session: Session, league_id: int
) -> None:
    add_managers(session, {ME: ("Invented entry A", "Invented manager A")}, ME)
    response = await get(f"/leagues/{league_id}/entries/{ME}/squad")
    assert assert_invalid(response, "entry_id") == "that is your own entry"
    assert response.json()["error"]["message"] == "entry_id: that is your own entry"


@pytest.mark.parametrize(
    ("path", "param", "location"),
    [
        ("900/entries/102/squad?gw=0", "gw", "query"),
        ("900/entries/102/squad?gw=39", "gw", "query"),
        ("900/entries/102/squad?gw=abc", "gw", "query"),
        ("-1/entries/102/squad", "id", "path"),
        ("abc/entries/102/squad", "id", "path"),
        ("900/entries/0/squad", "entry_id", "path"),
        ("900/entries/abc/squad", "entry_id", "path"),
    ],
)
async def test_invalid_squad_parameters(
    environment: pytest.MonkeyPatch, path: str, param: str, location: str
) -> None:
    assert_invalid(await get(f"/leagues/{path}"), param, location)


async def test_squad_p95_is_under_200_ms(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_full_size_league(session)
    for manager in (ME, RIVAL):
        add_manager_gameweek(session, manager)
    p95 = await p95_ms(SQUAD)
    print(f"squad p95: {p95:.1f} ms")
    assert p95 < 200


# --- The player ---


def add_my_squad(session: Session, *elements: int) -> None:
    """My completed entry run for gameweek 12, and an INVENTED snapshot of each player."""
    add_run(session, RUN_FINISHED, target_id=ME, gameweek=GAMEWEEK)
    session.add_all(
        PlayerGameweekSnapshot(
            player_id=element,
            gameweek=GAMEWEEK + 1,
            now_cost=80,
            cost_change_event=-1,
            cost_change_start=0,
            form=Decimal("5.0"),
            selected_by_percent=Decimal("10.0"),
            ep_next=None,
            points_per_game=Decimal("5.0"),
            total_points=60,
            minutes=1080,
            status=PlayerStatus.a,
            chance_of_playing_next_round=None,
            news="",
            news_added=None,
            transfers_in_event=10,
            transfers_out_event=30,
            captured_at=RUN_FINISHED,
        )
        for element in elements or (P08, P16)
    )
    session.commit()


async def store_real_squad(session: Session, writer: AsyncSession, now: datetime) -> None:
    """The worked squad with its report, exactly as the example of the design has it."""
    store(session, worked_rows())
    set_deadlines(session, now, passed=12)
    await refresh(writer, now - HOUR)


@pytest.fixture
def overlay(environment: pytest.MonkeyPatch, session: Session) -> None:
    """League 900, my squad in it, and snapshots of P08 and P16."""
    store_example(session)
    add_my_squad(session)


def test_player_examples_round_trip() -> None:
    response = PlayerResponse.model_validate(PLAYER_EXAMPLE)
    assert response.model_dump(mode="json") == PLAYER_EXAMPLE
    assert_json_types(response, PLAYER_EXAMPLE)
    [league] = LEAGUES_EXAMPLE
    view = PlayerLeagueView.model_validate(league)
    assert view.model_dump(mode="json") == league
    assert_json_types(view, league)


async def test_the_real_player_is_served(
    session: Session, writer: AsyncSession, now: datetime
) -> None:
    await store_real_squad(session, writer, now)
    before = stored_state(session)
    response = await get(f"/players/{HAALAND}")
    assert response.status_code == 200
    assert response.json() == PLAYER_EXAMPLE
    assert_envelope(response.json())
    assert stored_state(session) == before


async def test_the_league_overlay_is_served(
    overlay: None, session: Session, db: AsyncSession, redis: Redis
) -> None:
    await rebuild(db, redis, [])
    with pick_rows_read() as rows:
        body = (await get(f"/players/{P08}")).json()

    assert body["leagues"] == LEAGUES_EXAMPLE
    assert body["in_my_squad"] is True
    assert (body["status"], body["gameweek"], body["squad_as_of_gameweek"]) == ("complete", 13, 12)
    assert_json_types(PlayerResponse.model_validate(body), body)
    assert sorted(rows) == [1, 4]  # my pick and the four owners, never whole squads


async def test_without_redis_the_league_is_computed_from_the_picks(
    overlay: None, environment: pytest.MonkeyPatch
) -> None:
    environment.setenv("DELTAXI_REDIS_URL", REFUSED_REDIS)
    before = datetime.now(UTC).replace(microsecond=0)
    [league] = (await get(f"/players/{P08}")).json()["leagues"]
    assert before <= datetime.fromisoformat(league["computed_at"]) <= datetime.now(UTC)
    assert league | {"computed_at": LEAGUES_EXAMPLE[0]["computed_at"]} == LEAGUES_EXAMPLE[0]


async def test_a_rivals_player_has_no_squad_facts(
    session: Session, writer: AsyncSession, now: datetime
) -> None:
    await store_real_squad(session, writer, now)
    session.execute(delete(GameweekPick).where(col(GameweekPick.element_id) == HAALAND))
    session.commit()
    body = (await get(f"/players/{HAALAND}")).json()
    assert body == PLAYER_EXAMPLE | {"in_my_squad": False, "squad_facts": None}


async def test_my_player_without_a_report_has_no_squad_facts(overlay: None) -> None:
    body = (await get(f"/players/{P08}")).json()
    assert (body["in_my_squad"], body["squad_facts"]) == (True, None)
    player = body["player"]
    assert (player["ep_next"], player["chance_of_playing_next_round"], player["news_added"]) == (
        None,
        None,
        None,
    )
    assert (player["cost_change_event"], player["net_transfers_event"]) == (-1, -20)


async def test_a_league_where_nobody_owns_the_player(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, standings=[{"manager_id": ME, "rank": 1, "total": 690}])
    add_my_squad(session)
    body = (await get(f"/players/{P16}")).json()
    [league] = body["leagues"]
    assert (league["asset"], league["owners"], league["n_entries"]) == (None, [], 1)
    assert body["in_my_squad"] is False


async def test_only_leagues_with_metrics_are_listed_and_each_partial_one_is_named(
    overlay: None, session: Session, db: AsyncSession, redis: Redis
) -> None:
    mine, fourth = (
        {"manager_id": ME, "rank": 2, "total": 690},
        {"manager_id": 104, "rank": 1, "total": 700},
    )
    absent = {"manager_id": 105, "rank": 3, "total": 600}
    members = {
        898: [mine, fourth, absent],
        899: [mine, absent],
        901: [fourth],  # I am not in its standings yet
        902: [],  # not ingested
        903: [mine, fourth],
    }
    for league_id, standings in members.items():
        skipped = league_id == 903
        eligibility = LeagueEligibility.skipped_size if skipped else LeagueEligibility.eligible
        add_mini_league(session, league_id, eligibility=eligibility)
        add_standings(session, standings, league_id=league_id)

    body = (await get(f"/players/{P08}")).json()

    assert_envelope(body)
    assert body["status"] == "partial"
    listed = [(row["league"]["league_id"], row["metrics_status"]) for row in body["leagues"]]
    assert listed == [(898, "partial"), (899, "partial"), (LEAGUE_ID, "complete")]
    assert [owner["manager_id"] for owner in body["leagues"][0]["owners"]] == [ME, 104]
    assert body["leagues"][0]["owners"][1]["rank"] == 1  # the rank in this league
    assert body["leagues"][0]["asset"]["owners_count"] == 2
    assert body["partial"]["leagues"] == [
        {
            "league_id": league_id,
            "n_entries": entries,
            "expected_entries": entries + 1,
            "missing_entry_ids": [105],
            "missing_count": 1,
        }
        for league_id, entries in ((898, 2), (899, 1))
    ]


async def test_owners_are_those_the_snapshot_counted(
    environment: pytest.MonkeyPatch, session: Session, db: AsyncSession, redis: Redis
) -> None:
    """While a run is storing picks, the snapshot still counts the entries of the run before."""
    store_example(session, without_picks=[104])
    add_my_squad(session)
    await rebuild(db, redis, [])
    session.add(
        GameweekPick(
            manager_id=104,
            gameweek=GAMEWEEK,
            element_id=P08,
            position=8,
            multiplier=1,
            is_captain=False,
            is_vice_captain=False,
        )
    )
    session.commit()
    [league] = (await get(f"/players/{P08}")).json()["leagues"]
    assert league["missing_entry_ids"] == [104]
    assert [owner["manager_id"] for owner in league["owners"]] == [103, 101, 102]
    assert league["asset"]["owners_count"] == 3


async def test_a_removed_player_is_still_served(overlay: None, session: Session) -> None:
    session.get_one(Player, P08).removed = True
    session.get_one(PlayerGameweekSnapshot, (P08, 13)).status = PlayerStatus.u
    session.commit()
    response = await get(f"/players/{P08}")
    assert response.status_code == 200
    assert response.json()["player"]["status"] == "u"


# --- The player: stale ---


async def test_player_upstream_down_is_stale_and_can_be_partial_too(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, without_picks=[104])
    add_my_squad(session)
    add_run(session, RUN_FINISHED - HOUR, kind=RunKind.reference, target_id=None)
    body = (await get(f"/players/{P08}", upstream_down=True)).json()
    assert_envelope(body)
    assert (body["status"], body["stale"]["reason"]) == ("stale", "upstream_down")
    assert body["stale"]["since"] == iso(RUN_FINISHED - HOUR)  # the older of the two runs
    assert body["partial"]["leagues"][0]["missing_entry_ids"] == [104]


@pytest.mark.parametrize("kind", [RunKind.reference, RunKind.league])
async def test_a_failed_refresh_behind_the_player_is_stale(
    overlay: None, session: Session, kind: RunKind
) -> None:
    add_run(session, RUN_FINISHED, kind=RunKind.reference, target_id=None)
    target = LEAGUE_ID if kind is RunKind.league else None
    failed_at = RUN_FINISHED + HOUR
    add_run(
        session, failed_at, kind=kind, target_id=target, status=RunStatus.failed, error="no answer"
    )
    stale = (await get(f"/players/{P08}")).json()["stale"]
    assert (stale["reason"], stale["last_error"]) == ("refresh_failed", "no answer")
    assert stale["since"] == iso(RUN_FINISHED)


async def test_a_failure_the_player_does_not_depend_on_is_not_stale(
    overlay: None, session: Session
) -> None:
    add_mini_league(session, 902)
    add_league_run(session, league_id=902)
    add_league_run(session, RunStatus.failed, RUN_FINISHED + HOUR, league_id=902)
    assert (await get(f"/players/{P08}")).json()["status"] == "complete"


async def test_after_a_deadline_the_last_squad_is_served_as_stale(
    session: Session, writer: AsyncSession, now: datetime
) -> None:
    await store_real_squad(session, writer, now)
    set_deadlines(session, now, passed=13)
    body = (await get(f"/players/{HAALAND}")).json()
    assert_envelope(body)
    stale = body["stale"]
    assert (stale["reason"], stale["since"]) == ("awaiting_ingest", "2026-11-29T19:49:30Z")
    assert body == PLAYER_EXAMPLE | {"status": "stale", "stale": stale}


async def test_after_a_deadline_the_leagues_follow_the_last_squad(
    overlay: None, session: Session, db: AsyncSession, redis: Redis, now: datetime
) -> None:
    await rebuild(db, redis, [])
    set_deadlines(session, now, passed=13)
    body = (await get(f"/players/{P08}")).json()
    assert (body["status"], body["stale"]["reason"]) == ("stale", "awaiting_ingest")
    assert body["leagues"][0]["gameweek"] == 12
    assert body["leagues"][0]["owners"] == LEAGUES_EXAMPLE[0]["owners"]


async def test_after_the_last_deadline_the_last_gameweek_is_served(
    overlay: None, session: Session, now: datetime
) -> None:
    add_gameweek(session, 38, now - HOUR)
    add_run(session, now, target_id=ME, gameweek=38)
    session.get_one(PlayerGameweekSnapshot, (P08, 13)).gameweek = 38
    session.commit()
    body = (await get(f"/players/{P08}")).json()
    assert (body["gameweek"], body["squad_as_of_gameweek"]) == (38, 38)
    assert (body["status"], body["in_my_squad"], body["leagues"]) == ("complete", False, [])


# --- The player: errors ---


@pytest.mark.parametrize("element_id", [1, 2**31, 10**30])
async def test_unknown_player(environment: pytest.MonkeyPatch, element_id: int) -> None:
    response = await get(f"/players/{element_id}")
    assert_error(response, 404, "player_not_found", element_id=element_id)


@pytest.mark.parametrize("season_started", [True, False])
async def test_a_player_before_my_squad_is_ingested(
    environment: pytest.MonkeyPatch, session: Session, now: datetime, season_started: bool
) -> None:
    store_example(session)
    if not season_started:
        set_deadlines(session, now, passed=0)
    error = (await get(f"/players/{P08}")).json()["error"]
    assert error["code"] == "no_squad_yet"
    expected = "entry_not_ingested" if season_started else "season_not_started"
    assert error["details"]["reason"] == expected


async def test_a_player_without_a_snapshot_is_never_shown_with_older_numbers(
    overlay: None, session: Session
) -> None:
    session.get_one(PlayerGameweekSnapshot, (P08, 13)).gameweek = GAMEWEEK
    session.commit()
    assert_error(
        await get(f"/players/{P08}"),
        503,
        "data_incomplete",
        missing="snapshot of player 9008 for gameweek 13",
    )


@pytest.mark.parametrize("element_id", ["0", "-1", "abc"])
async def test_invalid_player_id(environment: pytest.MonkeyPatch, element_id: str) -> None:
    assert_invalid(await get(f"/players/{element_id}"), "element_id")


@pytest.mark.parametrize("path", [SQUAD, f"/players/{P08}"])
async def test_the_database_is_down(environment: pytest.MonkeyPatch, path: str) -> None:
    # Port 1 is privileged and unused, so connecting to it is refused at once.
    environment.setenv("DELTAXI_DATABASE_URL", "postgresql+psycopg://127.0.0.1:1/x")
    assert_error(await get(path), 503, "db_unavailable")


async def test_player_p95_is_under_200_ms(
    environment: pytest.MonkeyPatch, session: Session, db: AsyncSession, redis: Redis
) -> None:
    store_full_size_league(session)
    add_gameweek(session, GAMEWEEK + 1, datetime.now(UTC) + timedelta(days=6))
    add_my_squad(session)
    await rebuild(db, redis, [])
    p95 = await p95_ms(f"/players/{P08}")
    print(f"player p95: {p95:.1f} ms")
    assert p95 < 200


# --- On the recorded league ---

BENCH_BOOSTER = 648  # a recorded rival whose Bench Boost makes the bench count too


def raw_picks(manager: int) -> dict[str, Any]:
    return recorded(f"picks_{manager}_gw{RECORDED_GAMEWEEK}")


async def test_a_recorded_rival_matches_the_raw_picks(stored: None, session: Session) -> None:
    raw = {manager: raw_picks(manager) for manager in (RECORDED_ME, BENCH_BOOSTER)}
    for manager, response in raw.items():
        chip = response["active_chip"] and ChipName(response["active_chip"])
        add_manager_gameweek(session, manager, gameweek=RECORDED_GAMEWEEK, active_chip=chip)
        for pick in response["picks"]:
            row = session.get_one(GameweekPick, (manager, RECORDED_GAMEWEEK, pick["element"]))
            row.is_captain, row.is_vice_captain = pick["is_captain"], pick["is_vice_captain"]
    session.commit()
    bootstrap = recorded("bootstrap-static")
    elements = {row["id"]: row for row in bootstrap["elements"]}
    teams = {row["id"]: row["short_name"] for row in bootstrap["teams"]}
    kinds = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
    both = {p["element"] for p in raw[RECORDED_ME]["picks"]} & {
        p["element"] for p in raw[BENCH_BOOSTER]["picks"]
    }
    assert both

    body = (await get(f"/leagues/{RECORDED_LEAGUE}/entries/{BENCH_BOOSTER}/squad")).json()

    assert body["shared_element_ids"] == sorted(both)
    for side, picks, manager in (
        ("me", "my_picks", RECORDED_ME),
        ("rival", "rival_picks", BENCH_BOOSTER),
    ):
        standing = next(row for row in RECORDED_STANDINGS if row["entry"] == manager)
        assert (body[side]["rank"], body[side]["total"]) == (standing["rank"], standing["total"])
        assert body[side]["active_chip"] == raw[manager]["active_chip"]
        assert body[picks] == [
            {
                "element_id": pick["element"],
                "web_name": elements[pick["element"]]["web_name"],
                "team_short_name": teams[elements[pick["element"]]["team"]],
                "position": kinds[elements[pick["element"]]["element_type"]],
                "squad_slot": pick["position"],
                "multiplier": pick["multiplier"],
                "is_captain": pick["is_captain"],
                "is_vice_captain": pick["is_vice_captain"],
                "shared": pick["element"] in both,
            }
            for pick in sorted(raw[manager]["picks"], key=lambda pick: pick["position"])
        ]
    assert all(pick["multiplier"] == 1 for pick in body["rival_picks"][11:])


async def test_recorded_owners_match_the_raw_picks(
    stored: None, session: Session, now: datetime
) -> None:
    owned = {manager: dict(map(tuple, slots)) for manager, slots in RECORDED_PICKS.items()}
    row = next(row for row in recorded("bootstrap-static")["elements"] if row["id"] == HAALAND)
    add_gameweek(session, RECORDED_GAMEWEEK + 1, now + timedelta(days=6))
    # Recorded a gameweek later than the picks. This test checks the league numbers only.
    figures = recorded_snapshot(row)
    figures.gameweek = RECORDED_GAMEWEEK + 1
    session.add(figures)
    add_run(session, now, target_id=RECORDED_ME, gameweek=RECORDED_GAMEWEEK)

    body = (await get(f"/players/{HAALAND}")).json()

    [league] = body["leagues"]
    ranks = {row["entry"]: row["rank"] for row in RECORDED_STANDINGS}
    multipliers = {m: squad[HAALAND] for m, squad in owned.items() if HAALAND in squad}
    assert multipliers
    assert [(o["manager_id"], o["multiplier"], o["rank"]) for o in league["owners"]] == [
        (manager, multipliers[manager], ranks[manager])
        for manager in sorted(multipliers, key=lambda m: (-multipliers[m], ranks[m], m))
    ]
    assert league["asset"]["owners_count"] == len(multipliers)
    exact = Fraction(100 * sum(multipliers.values()), len(owned))
    assert abs(Fraction(league["asset"]["ml_eo_pct"]) - exact) <= Fraction(1, 200)
    assert body["in_my_squad"] is (HAALAND in owned[RECORDED_ME])
