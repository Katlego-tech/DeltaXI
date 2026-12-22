"""Me against the league leader: the pure comparison, then GET /leagues/{id}/differentials.

INVENTED DATA: the league, entries and players are made up (see `test_metrics`).
"""

import json
from collections.abc import Mapping, Sequence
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
    add_managers,
    add_mini_league,
    assert_envelope,
    assert_error,
    assert_json_types,
    get,
    p95_ms,
    store_example,
    store_full_size_league,
)
from sqlalchemy import Engine, event
from sqlmodel import Session
from test_metrics import LEAGUE, ME, example_picks

from app.api.leagues import DifferentialsResponse
from app.main import create_app
from app.metrics import (
    LeagueEntryRow,
    MissingPicksError,
    differential_vs,
    leader_comparison,
    pick_comparison_target,
)
from app.models import LeagueEligibility, RunStatus

DIFFERENTIALS = f"/leagues/{LEAGUE_ID}/differentials"
EXAMPLE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/api/league-differentials.json").read_text()
)
MAIN = {"standings": LEAGUE["standings"], "expected": LEAGUE["expected"]["comparison_main"]}
I_LEAD = LEAGUE["variant_i_am_leader"]
LEADER_RULE_CASES = LEAGUE["leader_rule_cases"]


def entries(standings: Sequence[Mapping[str, int]]) -> list[LeagueEntryRow]:
    return [LeagueEntryRow(**row) for row in standings]


# --- The comparison ---


@pytest.mark.parametrize("case", [MAIN, I_LEAD], ids=["against the leader", "I am the leader"])
def test_the_worked_comparisons(case: dict[str, Any]) -> None:
    comparison = leader_comparison(example_picks(), entries(case["standings"]), ME)
    assert comparison.model_dump(mode="json") == case["expected"]


def test_a_captaincy_swap_shows_on_both_captains() -> None:
    deltas = {row.element_id: row.delta for row in differential_vs(example_picks(), ME, 102)}
    assert deltas[9016] == -2  # the leader's captain, not mine at all
    assert deltas[9008] == 1  # my captain, whom the leader plays uncaptained


def test_equal_multipliers_are_left_out() -> None:
    elements = {row.element_id for row in differential_vs(example_picks(), ME, 102)}
    # Both start P01 and P10; both bench P13; P20 is owned by neither.
    assert elements.isdisjoint({9001, 9010, 9013, 9020})


def test_identical_squads_have_no_differentials() -> None:
    mine = example_picks(ME)
    copied = [row.model_copy(update={"manager_id": 102}) for row in mine]
    assert differential_vs([*mine, *copied], ME, 102) == []


@pytest.mark.parametrize("case", LEADER_RULE_CASES, ids=lambda case: case["name"])
def test_leader_rule(case: dict[str, Any]) -> None:
    rows = entries(case["standings"])
    expected = (case["expected"]["rival_manager_id"], case["expected"]["compared_against"])
    assert pick_comparison_target(rows, case["me"]) == expected
    assert pick_comparison_target(rows[::-1], case["me"]) == expected


@pytest.mark.parametrize("standings", [[], [{"manager_id": 102, "rank": 1, "total": 702}]])
def test_i_must_be_in_the_standings(standings: list[dict[str, int]]) -> None:
    with pytest.raises(ValueError, match="101"):
        pick_comparison_target(entries(standings), ME)


def test_alone_there_is_nobody_to_compare_with() -> None:
    with pytest.raises(ValueError, match="only entry"):
        pick_comparison_target([LeagueEntryRow(manager_id=ME, rank=1, total=690)], ME)


def test_no_comparison_with_myself() -> None:
    with pytest.raises(ValueError, match="101"):
        differential_vs(example_picks(), ME, ME)


@pytest.mark.parametrize("missing", [ME, 102])
def test_missing_picks_name_the_manager(missing: int) -> None:
    present = {101, 102, 103, 104} - {missing}
    with pytest.raises(MissingPicksError) as error:
        differential_vs(example_picks(*present), ME, 102)
    assert error.value.manager_id == missing


# --- The endpoint ---


def test_design_example_round_trips() -> None:
    response = DifferentialsResponse.model_validate(EXAMPLE)
    assert response.model_dump(mode="json") == EXAMPLE
    assert_json_types(response, EXAMPLE)


async def test_against_the_leader(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    before = datetime.now(UTC).replace(microsecond=0)

    response = await get(DIFFERENTIALS)
    body = response.json()

    assert response.status_code == 200
    assert_envelope(body)
    assert before <= datetime.fromisoformat(body["computed_at"]) <= datetime.now(UTC)
    assert body | {"computed_at": EXAMPLE["computed_at"]} == EXAMPLE


async def test_when_i_lead_against_second_place(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, standings=I_LEAD["standings"])

    body = (await get(f"{DIFFERENTIALS}?gw={GAMEWEEK}")).json()

    assert (body["rival_manager_id"], body["compared_against"]) == (103, "second")
    assert body["rival"] == {
        "manager_id": 103,
        "entry_name": "Invented entry C",
        "player_name": "Invented manager C",
        "rank": 2,
        "total": 702,
    }
    assert (body["me"]["manager_id"], body["me"]["rank"], body["me"]["total"]) == (101, 1, 710)
    metric_fields = ("element_id", "my_multiplier", "rival_multiplier", "delta")
    rows = [{field: row[field] for field in metric_fields} for row in body["rows"]]
    assert rows == I_LEAD["expected"]["rows"]


async def test_another_missing_entry_does_not_make_it_partial(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, without_picks=[104])
    body = (await get(DIFFERENTIALS)).json()
    assert (body["status"], body["partial"]) == ("complete", None)
    assert body["rows"] == EXAMPLE["rows"]


async def test_only_two_squads_are_read(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    rows_read: list[int] = []

    def count_pick_rows(_connection: Any, cursor: Any, statement: str, *_: Any) -> None:
        if "FROM gameweekpick" in statement:
            rows_read.append(cursor.rowcount)

    event.listen(Engine, "after_cursor_execute", count_pick_rows)
    try:
        assert (await get(DIFFERENTIALS)).status_code == 200
    finally:
        event.remove(Engine, "after_cursor_execute", count_pick_rows)

    assert sorted(rows_read) == [1, 30]  # is there any data at all, then my squad and the rival's


@pytest.mark.parametrize(
    ("standings", "rival", "compared_against", "place"),
    [
        (LEAGUE["standings"], 102, "leader", "the league leader"),
        (I_LEAD["standings"], 103, "second", "second place"),
    ],
)
async def test_the_rivals_picks_are_missing(
    environment: pytest.MonkeyPatch,
    session: Session,
    standings: list[dict[str, int]],
    rival: int,
    compared_against: str,
    place: str,
) -> None:
    store_example(session, standings=standings, without_picks=[rival])
    message = assert_error(
        await get(DIFFERENTIALS),
        409,
        "comparison_target_missing_picks",
        league_id=LEAGUE_ID,
        gameweek=GAMEWEEK,
        entry_id=rival,
        compared_against=compared_against,
    )
    assert message == (
        f"picks for entry {rival} ({place}) are not stored for gameweek 12, "
        "so no comparison can be made"
    )


async def test_i_am_the_only_entry(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session, standings=[{"manager_id": ME, "rank": 1, "total": 690}])
    assert_error(
        await get(DIFFERENTIALS),
        409,
        "no_comparison_target",
        league_id=LEAGUE_ID,
        gameweek=GAMEWEEK,
    )


async def test_nothing_ingested(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    response = await get(f"{DIFFERENTIALS}?gw=13")
    message = assert_error(response, 404, "no_league_data", league_id=LEAGUE_ID, gameweek=13)
    assert message == "no data for league 900 gameweek 13"


async def test_standings_without_any_picks_are_no_data(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, without_picks=[101, 102, 103, 104])
    response = await get(DIFFERENTIALS)
    assert_error(response, 404, "no_league_data", league_id=LEAGUE_ID, gameweek=GAMEWEEK)


@pytest.mark.parametrize("absent_from", ["picks", "standings"])
async def test_my_picks_are_missing(
    environment: pytest.MonkeyPatch, session: Session, absent_from: str
) -> None:
    if absent_from == "picks":
        store_example(session, without_picks=[ME])
    else:
        store_example(session, standings=[r for r in LEAGUE["standings"] if r["manager_id"] != ME])
    assert_error(
        await get(DIFFERENTIALS),
        404,
        "my_picks_missing",
        league_id=LEAGUE_ID,
        gameweek=GAMEWEEK,
        manager_id=ME,
    )


async def test_unknown_and_skipped_leagues(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    add_managers(session, {ME: ("Invented entry A", "Invented manager A")}, ME)
    add_mini_league(session, 902, eligibility=LeagueEligibility.skipped_public)
    unknown = await get("/leagues/901/differentials")
    skipped = await get("/leagues/902/differentials")
    assert_error(unknown, 404, "league_not_found", league_id=901)
    assert skipped.json()["error"]["code"] == "league_skipped"


async def test_a_failed_refresh_is_stale(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    failed_at = RUN_FINISHED + timedelta(hours=1)
    add_league_run(session, RunStatus.failed, failed_at, error="FPL is down")

    body = (await get(DIFFERENTIALS)).json()

    assert_envelope(body)
    assert (body["status"], body["stale"]["reason"]) == ("stale", "refresh_failed")
    assert body["stale"]["since"] == body["standings_as_of"] == "2026-11-29T19:51:10Z"


async def test_upstream_down_is_stale(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    body = (await get(DIFFERENTIALS, upstream_down=True)).json()
    assert (body["status"], body["stale"]["reason"]) == ("stale", "upstream_down")


async def test_no_request_reaches_fpl(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    app = create_app()
    app.state.fpl_client = NoFplCalls()
    async with running(app) as client:
        assert (await client.get(f"/api/v1{DIFFERENTIALS}")).status_code == 200


async def test_p95_is_under_200_ms(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_full_size_league(session)
    p95 = await p95_ms(DIFFERENTIALS)
    print(f"differentials p95: {p95:.1f} ms")
    assert p95 < 200
