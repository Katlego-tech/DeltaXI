"""GET /api/v1/strategies and /strategies/{id} on the worked squad of the strategy design.

The players, fixtures and verdicts of `fixtures/api/strategies.json` and
`strategy_detail_captaincy.json` are the real worked examples; the squad itself is constructed.
INVENTED DATA: every league with its managers, totals and picks, here and in
`strategy_detail_minileague*.json`. The narrative sentences were written for the design or for
these tests; no model produced them.
"""

import asyncio
import copy
import json
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import running
from fake_claude import MODEL, USAGE_COST, FakeClaude, message
from league_example import (
    NoFplCalls,
    add_league_run,
    add_mini_league,
    assert_envelope,
    assert_error,
    get,
    p95_ms,
)
from pydantic import BaseModel
from sqlalchemy import delete
from sqlmodel import Session, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from test_api_me import NAMES, deadline
from test_api_report import HOUR, NO_TEXT, add_run, assert_json_types, iso, set_deadlines
from test_api_report import now as now  # a fixture
from test_grounding import STRATEGY_PAYLOAD, general, good_strategy, specific
from test_narrative import KEY
from test_narrative import claude as claude  # a fixture
from test_report_facts import EXPECTED_HASH, GW, ME, TOUGH_RUN_FDR, G
from test_strategies import (
    ALYSSON,
    HAALAND,
    IDS,
    RAYA,
    WORKED,
    Failing,
    default_settings,  # noqa: F401  (an autouse fixture)
    expected_hash,
    thresholds,
)
from test_strategy_store import RIVAL, add_league
from test_strategy_store import rivals as rivals  # fixtures
from test_strategy_store import stored as stored

import app.strategies as strategies
from app.api.strategies import StrategyDetailResponse, StrategyListResponse
from app.main import create_app
from app.models import (
    Fixture,
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    MiniLeague,
    NarrativeStatus,
    PlayerGameweekSnapshot,
    Report,
    RunKind,
    RunStatus,
    StrategyResult,
)
from app.narrative import prompts
from app.narrative.client import Narrator
from app.narrative.grounding import cited_value
from app.narrative.strategy_explainer import strategy_payload
from app.report.facts import IncompleteData, SquadFacts
from app.snapshots import refresh_report
from app.strategies import get_strategy
from app.strategies.store import refresh_strategies

type Json = dict[str, Any]

LIST = "/strategies"
FIXTURES = Path(__file__).parent / "fixtures/api"
MINUTE = timedelta(minutes=1)


def example(name: str) -> Json:
    value: Json = json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))
    return value


LISTED = example("strategies")
CAPTAINCY = example("strategy_detail_captaincy")
NEEDS_LEAGUE = example("strategy_detail_minileague")
LEAGUE_9001 = example("strategy_detail_minileague_league_9001")
NO_EXPLANATION = {
    **{key: value for key, value in NO_TEXT.items() if key != "sentences"},
    "explanation": None,
    "application": None,
}


async def facts_step(db: AsyncSession, at: datetime, **changes: str) -> None:
    """What the refresh job does after it has stored new data."""
    db.expire_all()
    await refresh_report(db, ME, GW, tough_run_fdr=TOUGH_RUN_FDR, generated_at=at)
    await refresh_strategies(db, ME, GW, thresholds=thresholds(**changes), generated_at=at)
    await db.commit()


@pytest.fixture
def ready(environment: pytest.MonkeyPatch, stored: None, session: Session, now: datetime) -> None:
    """Everything the facts step reads, fetched in the last hours."""
    for snapshot in session.exec(select(PlayerGameweekSnapshot)):
        snapshot.captured_at = now - HOUR
    for fixture in session.exec(select(Fixture)):
        fixture.updated_at = now - HOUR
    for run in session.exec(select(IngestionRun)):
        run.started_at, run.finished_at = now - 3 * HOUR - MINUTE, now - 3 * HOUR
    session.commit()
    set_deadlines(session, now, passed=G)
    add_run(session, now - HOUR, kind=RunKind.reference, target_id=None)


@pytest.fixture
async def board(ready: None, session: Session, db: AsyncSession, now: datetime) -> None:
    """The six results without an ingested league. The league names are those of the examples."""
    add_mini_league(session, 9100, size=250000, eligibility=LeagueEligibility.skipped_public)
    add_mini_league(session, 9200, size=215, eligibility=LeagueEligibility.skipped_size)
    for league in session.exec(select(MiniLeague)):
        league.name = NAMES[league.id]
    session.commit()
    await facts_step(db, now - HOUR)


@pytest.fixture
async def leagues(
    ready: None, rivals: None, session: Session, db: AsyncSession, now: datetime
) -> None:
    """Invented leagues 9001, where I am behind, and 9002, where an entry has no picks."""
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    add_league(session, 9002, {ME: 720, RIVAL: 709, 8002: 700}, run=RunStatus.partial)
    await facts_step(db, now - HOUR)


def rows_of(session: Session, strategy_id: str, league_id: int | None = None) -> list[Any]:
    """The stored rows of one strategy, oldest first."""
    session.expire_all()
    return list(
        session.exec(
            select(StrategyResult)
            .where(StrategyResult.strategy_id == strategy_id, StrategyResult.league_id == league_id)
            .order_by(col(StrategyResult.generated_at))
        )
    )


def change_player(session: Session, element_id: int, **columns: Any) -> None:
    snapshot = session.get_one(PlayerGameweekSnapshot, (element_id, GW))
    for name, value in columns.items():
        setattr(snapshot, name, value)
    session.commit()


async def listed(**options: Any) -> Json:
    response = await get(LIST, **options)
    assert response.status_code == 200
    body: Json = response.json()
    assert_envelope(body)
    return body


async def item(strategy_id: str, league_id: int | None = None, **options: Any) -> Json:
    items = (await listed(**options))["strategies"]
    [found] = [i for i in items if (i["strategy_id"], i["league_id"]) == (strategy_id, league_id)]
    return found  # type: ignore[no-any-return]


async def detail(path: str, **options: Any) -> Json:
    response = await get(f"{LIST}/{path}", **options)
    assert response.status_code == 200, response.text
    body: Json = response.json()
    assert_envelope(body)
    return body


# --- The examples ---


@pytest.mark.parametrize(
    ("model", "body"),
    [
        (StrategyListResponse, LISTED),
        (StrategyDetailResponse, CAPTAINCY),
        (StrategyDetailResponse, NEEDS_LEAGUE),
        (StrategyDetailResponse, LEAGUE_9001),
    ],
    ids=["list", "captaincy", "needs-league", "league"],
)
def test_examples_round_trip(model: type[BaseModel], body: Json) -> None:
    response = model.model_validate(body)
    assert response.model_dump(mode="json") == body
    assert_json_types(response, body)


def test_every_facts_type_keeps_its_own_class() -> None:
    for strategy_id, facts, verdict in WORKED:
        body = CAPTAINCY | {"strategy_id": strategy_id, "facts": facts, "verdict": verdict}
        response = StrategyDetailResponse.model_validate(body)
        assert response.model_dump(mode="json")["facts"] == facts


HASHES = {strategy_id: expected_hash(facts, verdict) for strategy_id, facts, verdict in WORKED}


async def test_the_list_is_the_design_example(board: None, now: datetime) -> None:
    """Hashes and times in the example are illustrative."""
    built = iso(now - HOUR)
    items = [
        row | {"facts_hash": HASHES[row["strategy_id"]], "generated_at": built}
        for row in LISTED["strategies"]
    ]
    assert await listed() == LISTED | {"generated_at": built, "strategies": items}


def served_now(body: Json, now: datetime) -> Json:
    """An example with the real hash and the times of this test."""
    source = {
        "bootstrap_fetched_at": iso(now - HOUR),
        "fixtures_fetched_at": iso(now - HOUR),
        "picks_fetched_at": iso(now - 3 * HOUR),
    }
    return body | {
        "generated_at": iso(now - HOUR),
        "facts_hash": expected_hash(body["facts"], body["verdict"]),
        "squad_facts_hash": EXPECTED_HASH,
        "squad_facts": body["squad_facts"] | {"source": source},
    }


async def test_mini_league_tactics_need_a_league(board: None, now: datetime) -> None:
    assert await detail("minileague") == served_now(NEEDS_LEAGUE, now)


async def test_mini_league_tactics_for_a_league(leagues: None, now: datetime) -> None:
    body = await detail("minileague?league_id=9001")
    assert body == served_now(LEAGUE_9001, now)


async def test_every_strategy_is_served_from_its_row(board: None) -> None:
    for strategy_id, facts, verdict in WORKED:
        body = await detail(strategy_id)
        assert (body["facts"], body["verdict"]) == (facts, verdict)
        assert (body["title"], body["strategy_id"]) == (
            get_strategy(strategy_id).title,
            strategy_id,
        )
        assert body["narrative"] == NO_EXPLANATION | {"reason": "no_key"}
        assert (body["leagues"] is None) == (strategy_id != "minileague")


def resolve(pointer: str, body: Json) -> Any:
    """The design's section 3.8: what an absolute pointer means in a strategy response."""
    prefix = f"/strategies/{body['strategy_id']}"
    documents = {
        "/squad/": body["squad_facts"],
        f"{prefix}/facts/": body["facts"],
        f"{prefix}/verdict/": body["verdict"],
    }
    [(start, value)] = [(s, d) for s, d in documents.items() if pointer.startswith(s)]
    for part in pointer.removeprefix(start).split("/"):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def absolute_refs(body: Json) -> Iterator[str]:
    yield from (f"/strategies/{body['strategy_id']}/facts{r}" for r in body["verdict"]["fact_refs"])
    for section in ("explanation", "application"):
        for sentence in body["narrative"][section] or []:
            yield from sentence["fact_refs"]


async def test_every_fact_ref_resolves(leagues: None) -> None:
    paths = [*IDS[:5], "minileague?league_id=9001", "minileague?league_id=9002"]
    for body in (CAPTAINCY, NEEDS_LEAGUE, LEAGUE_9001, *[await detail(path) for path in paths]):
        refs = list(absolute_refs(body))
        assert refs
        for ref in refs:
            resolve(ref, body)


# --- Leagues ---


async def test_the_list_has_an_item_for_each_ingested_league(leagues: None) -> None:
    body = await listed()
    items = body["strategies"]
    assert [(i["strategy_id"], i["league_id"]) for i in items] == [
        *((id_, None) for id_ in IDS[:5]),
        ("minileague", 9001),
        ("minileague", 9002),
    ]
    assert items[5]["league_name"] == "Invented league 9001"
    assert items[5]["href"] == "/api/v1/strategies/minileague?league_id=9001"
    assert [league["analysed"] for league in body["leagues"]["leagues"]] == [True, True]


async def test_a_partial_league_marks_what_reads_it(leagues: None) -> None:
    partial = {
        "leagues": [
            {
                "league_id": 9002,
                "n_entries": 2,
                "expected_entries": 3,
                "missing_entry_ids": [8002],
                "missing_count": 1,
            }
        ]
    }
    body = await listed()
    reads_it = {"template": partial, "captaincy": partial}
    for row in body["strategies"]:
        expected = partial if row["league_id"] == 9002 else reads_it.get(row["strategy_id"])
        assert row["partial"] == expected
        assert row["status"] == ("partial" if expected else "complete")
    assert (body["status"], body["partial"]) == ("partial", partial)

    behind = await detail("minileague?league_id=9002")
    assert (behind["status"], behind["partial"]) == ("partial", partial)
    assert behind["verdict"]["summary"].endswith("Computed over 2 of 3 entries (partial).")
    assert (await detail("captaincy"))["partial"] == partial
    assert (await detail("chips"))["partial"] is None


async def assert_bad_league_id(path: str) -> None:
    response = await get(f"{LIST}/{path}")
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    [problem] = error["details"]["errors"]
    assert (problem["param"], problem["location"]) == ("league_id", "query")
    assert problem["message"]


async def test_the_league_parameter(leagues: None, session: Session) -> None:
    add_league(session, 9003, {ME: 720}, eligibility=LeagueEligibility.skipped_size, size=215)
    add_league(session, 9004, {RIVAL: 760, ME: 720}, run=None)
    for path in ("minileague", "minileague?league_id=0", "captaincy?league_id=9001"):
        await assert_bad_league_id(path)
    unknown = await get(f"{LIST}/minileague?league_id=77")
    assert_error(unknown, 404, "league_not_found", league_id=77)
    assert_error(
        await get(f"{LIST}/minileague?league_id=9003"),
        404,
        "league_skipped",
        league_id=9003,
        eligibility="skipped_size",
        size=215,
        size_cap=100,
        skip_reason="skipped — 215 entries exceeds the cap of 100",
    )
    nothing = await get(f"{LIST}/minileague?league_id=9004")
    message = assert_error(nothing, 404, "no_league_data", league_id=9004, gameweek=G)
    assert message == "no data for league 9004 gameweek 12"


async def test_the_result_without_a_league_is_not_served_once_one_is_ingested(
    ready: None, rivals: None, session: Session, db: AsyncSession, now: datetime
) -> None:
    await facts_step(db, now - HOUR)
    assert (await item("minileague"))["verdict"]["outcome"] == "needs_league_data"

    # Ingested, but not yet seen by a facts step.
    add_league(session, 9001, {RIVAL: 760, ME: 720})
    waiting = await item("minileague", 9001)
    assert (waiting["available"], waiting["verdict"]) == (False, None)
    assert waiting["unavailable_reason"] == (
        "no result stored for strategy minileague for gameweek 13"
    )
    await assert_bad_league_id("minileague")
    path = f"{LIST}/minileague?league_id=9001"
    what = "result of strategy minileague for league 9001 for gameweek 13"
    assert_error(await get(path), 503, "data_not_ready", what=what)

    await facts_step(db, now)
    rows = [i for i in (await listed())["strategies"] if i["strategy_id"] == "minileague"]
    assert [(row["league_id"], row["available"]) for row in rows] == [(9001, True)]
    assert len(rows_of(session, "minileague")) == 1  # the other is still stored


async def test_a_league_that_can_no_longer_be_computed_shows_nothing_old(
    leagues: None, session: Session, db: AsyncSession, now: datetime
) -> None:
    """Without my standing the league raises. The facts step then dates the null row, too."""
    for entry in session.exec(select(LeagueEntry).where(LeagueEntry.manager_id == ME)):
        session.delete(entry)
    session.commit()
    await facts_step(db, now)
    assert rows_of(session, "minileague")[-1].generated_at == now
    rows = [i for i in (await listed())["strategies"] if i["strategy_id"] == "minileague"]
    assert [(row["league_id"], row["verdict"], row["facts_hash"]) for row in rows] == [
        (9001, None, None),
        (9002, None, None),
    ]
    assert rows[0]["unavailable_reason"] == (
        "strategy minileague could not be computed from the current data for gameweek 13"
    )


# --- Unavailable ---


def without(monkeypatch: pytest.MonkeyPatch, *strategy_ids: str) -> None:
    """Make these strategies raise in the next facts step."""
    registry = []
    for strategy in strategies.REGISTRY:
        broken = Failing()
        broken.id = strategy.id
        registry.append(broken if strategy.id in strategy_ids else strategy)
    monkeypatch.setattr(strategies, "REGISTRY", tuple(registry))


@pytest.mark.parametrize("computed_before", [False, True])
async def test_a_strategy_that_could_not_be_computed(
    ready: None,
    db: AsyncSession,
    now: datetime,
    monkeypatch: pytest.MonkeyPatch,
    computed_before: bool,
) -> None:
    if computed_before:
        await facts_step(db, now - 2 * HOUR)
    with monkeypatch.context() as patch:
        without(patch, "template")
        await facts_step(db, now - HOUR)
    body = await listed()
    assert body["generated_at"] == iso(now - HOUR)
    assert body["strategies"][0] == {
        "strategy_id": "template",
        "title": "Template players",
        "league_id": None,
        "league_name": None,
        "href": "/api/v1/strategies/template",
        "available": False,
        "unavailable_reason": (
            "strategy template could not be computed from the current data for gameweek 13"
            if computed_before
            else "no result stored for strategy template for gameweek 13"
        ),
        "status": "complete",
        "partial": None,
        "verdict": None,
        "facts_hash": None,
        "generated_at": None,
    }
    assert all(row["available"] for row in body["strategies"][1:])
    response = await get(f"{LIST}/template")
    message = assert_error(
        response, 503, "data_not_ready", what="result of strategy template for gameweek 13"
    )
    assert response.headers["Retry-After"] == "10"
    assert ("could not be computed from the current data" in message) == computed_before


async def test_nothing_is_built_yet(ready: None, session: Session, db: AsyncSession) -> None:
    what = "strategy results for gameweek 13"
    for path in (LIST, f"{LIST}/captaincy", f"{LIST}/minileague"):
        response = await get(path)
        assert_error(response, 503, "data_not_ready", what=what)
        assert response.headers["Retry-After"] == "10"


async def test_results_without_a_report_are_not_served(board: None, session: Session) -> None:
    session.execute(delete(Report))
    session.commit()
    for path in (LIST, f"{LIST}/captaincy"):
        assert_error(
            await get(path), 503, "data_not_ready", what="strategy results for gameweek 13"
        )


async def test_a_facts_step_that_lacked_data(ready: None, session: Session, now: datetime) -> None:
    missing = f"snapshot of player {RAYA} for gameweek {GW}"
    add_run(session, now, status=RunStatus.failed, error=str(IncompleteData(missing)))
    for path in (LIST, f"{LIST}/captaincy"):
        assert_error(await get(path), 503, "data_incomplete", missing=missing)


async def test_an_unknown_strategy(board: None) -> None:
    response = await get(f"{LIST}/wildcards")
    assert_error(response, 404, "strategy_not_found", strategy_id="wildcards", known=IDS)


async def test_there_is_no_squad_before_the_season_and_no_advice_after_it(
    board: None, session: Session, now: datetime
) -> None:
    for path in (LIST, f"{LIST}/captaincy"):
        set_deadlines(session, now, passed=0)
        assert_error(
            await get(path),
            404,
            "no_squad_yet",
            reason="season_not_started",
            last_error=None,
            next_deadline_time=deadline(session, 1),
        )
        set_deadlines(session, now, passed=38)
        assert_error(await get(path), 404, "season_complete", gameweek=38)


async def test_a_bad_narrative_parameter(board: None) -> None:
    assert (await get(f"{LIST}/captaincy?narrative=maybe")).status_code == 422


# --- Stale ---


async def test_stale_reasons(board: None, session: Session, now: datetime) -> None:
    async def reasons() -> set[str]:
        bodies = [await listed(), await detail("captaincy")]
        assert {row["status"] for row in bodies[0]["strategies"]} == {"stale"}
        assert {body["stale"]["since"] for body in bodies} == {iso(now - 3 * HOUR)}
        return {body["stale"]["reason"] for body in bodies}

    down = await listed(upstream_down=True)
    assert (down["status"], down["stale"]["reason"]) == ("stale", "upstream_down")
    set_deadlines(session, now, passed=GW)
    assert await reasons() == {"awaiting_ingest"}
    assert (await listed())["gameweek"] == GW
    add_run(session, now, status=RunStatus.failed, error="FPL is down")
    assert await reasons() == {"refresh_failed"}


async def test_old_player_data_is_overdue(
    ready: None, session: Session, db: AsyncSession, now: datetime
) -> None:
    for snapshot in session.exec(select(PlayerGameweekSnapshot)):
        snapshot.captured_at = now - 25 * HOUR
    session.commit()
    await facts_step(db, now)
    assert (await listed())["stale"]["reason"] == "refresh_overdue"


async def test_a_failed_league_refresh_makes_only_its_readers_stale(
    leagues: None, session: Session, now: datetime
) -> None:
    add_league_run(
        session, RunStatus.failed, now, league_id=9001, gameweek=G, error="standings failed"
    )
    body = await listed()
    assert body["stale"]["reason"] == "refresh_failed"
    assert body["stale"]["last_error"] == "standings failed"
    stale = [
        (i["strategy_id"], i["league_id"]) for i in body["strategies"] if i["status"] == "stale"
    ]
    assert stale == [("template", None), ("captaincy", None), ("minileague", 9001)]
    assert (await detail("chips"))["stale"] is None
    assert (await detail("minileague?league_id=9001"))["stale"]["reason"] == "refresh_failed"


# --- What a request may touch ---


async def test_no_request_reaches_fpl(leagues: None) -> None:
    app = create_app()
    app.state.fpl_client = NoFplCalls()
    async with running(app) as client:
        for path in (LIST, f"{LIST}/captaincy", f"{LIST}/minileague?league_id=9002"):
            assert (await client.get(f"/api/v1{path}")).status_code == 200


@pytest.mark.parametrize("path", [LIST, f"{LIST}/captaincy", f"{LIST}/minileague?league_id=9002"])
async def test_p95_is_under_200_ms(leagues: None, path: str) -> None:
    p95 = await p95_ms(path)
    print(f"{path} p95: {p95:.1f} ms")
    assert p95 < 200


# --- The payload and the prompt ---


def squad_facts() -> SquadFacts:
    return SquadFacts.model_validate(CAPTAINCY["squad_facts"])


def result(strategy_id: str, facts: Json, verdict: Json) -> StrategyResult:
    return StrategyResult(
        manager_id=ME,
        gameweek=GW,
        strategy_id=strategy_id,
        facts=facts,
        verdict=verdict,
        facts_hash="",
        explanation_status=NarrativeStatus.not_requested,
        generated_at=datetime.now(UTC),
    )


def keys(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        yield from value
    for child in value.values() if isinstance(value, dict) else value:
        if isinstance(child, dict | list):
            yield from keys(child)


def test_the_payload_is_the_worked_one() -> None:
    assert strategy_payload(result(*WORKED[0]), squad_facts()) == STRATEGY_PAYLOAD


@pytest.mark.parametrize(
    "worked",
    [*WORKED, ("minileague", LEAGUE_9001["facts"], LEAGUE_9001["verdict"])],
    ids=[*IDS, "league"],
)
def test_the_payload_holds_one_strategy_and_the_players_in_its_facts(
    worked: tuple[str, Json, Json],
) -> None:
    strategy_id, facts, verdict = worked
    payload = strategy_payload(result(*worked), squad_facts())
    assert payload.keys() == {
        "gameweek",
        "squad_as_of_gameweek",
        "squad_from_gameweek",
        "squad",
        "strategies",
    }
    assert payload["strategies"].keys() == {strategy_id}
    in_facts = {int(id_) for id_ in re.findall(r'"element_id": (\d+)', json.dumps(facts))}
    squad = {int(id_) for id_ in squad_facts().players}
    assert {int(id_) for id_ in payload["squad"]["players"]} == in_facts & squad
    excluded = {"news_added", "kickoff_time", "fixture_id", "opponent_team_id", "manager_id"}
    assert set(keys(payload)).isdisjoint(excluded | {"my_manager_id", "leader_manager_id"})
    # Every fact the verdict cites is there, unless it is null.
    refs = payload["strategies"][strategy_id]["verdict"]["fact_refs"]
    for ref, own in zip(refs, verdict["fact_refs"], strict=True):
        assert ref == f"/strategies/{strategy_id}/facts{own}"
        assert cited_value(ref, payload) == cited_value(own, facts)


def test_players_in_an_id_list_are_included() -> None:
    """INVENTED: a blank gameweek for two players of the squad and one from outside it."""
    strategy_id, facts, verdict = WORKED[4]
    week = {
        "gameweek": 16,
        "kind": "blank",
        "team_short_names": ["MCI"],
        "squad_player_ids": [HAALAND, RAYA, 999_999],
        "squad_player_count": 3,
    }
    payload = strategy_payload(
        result(strategy_id, facts | {"special_gameweeks": [week]}, verdict), squad_facts()
    )
    assert set(payload["squad"]["players"]) == {str(HAALAND), str(RAYA)}


SENTENCES = {"type": "array", "items": {"$ref": "#/$defs/Sentence"}}
DESIGN_SCHEMA = {
    "type": "object",
    "properties": {
        "strategy_id": {"type": "string", "enum": IDS},
        "explanation": SENTENCES,
        "application": SENTENCES,
    },
    "required": ["strategy_id", "explanation", "application"],
    "additionalProperties": False,
    "$defs": {
        "Sentence": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "kind": {"type": "string", "enum": ["specific", "general"]},
                "fact_refs": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["text", "kind", "fact_refs"],
            "additionalProperties": False,
        }
    },
}
DESIGN_TASK = """\
Task: explain the strategy "captaincy" ("Captaincy") and apply it to this squad for GW13.
Return a StrategyExplanation whose strategy_id is "captaincy". explanation: 2 to 4 general \
sentences saying what the strategy is and why FPL managers use it. application: 2 to 6 specific \
sentences (1 to 6 when the verdict outcome is not_applicable or needs_league_data). The first \
application sentence restates the verdict summary in your own words and cites \
/strategies/captaincy/verdict/summary and /strategies/captaincy/verdict/outcome. The other \
application sentences apply the strategy's facts to the squad and cite the facts they use.
<facts>
"""


# --- Explanations ---


def output_of(strategy_id: str, narrative: Json) -> Json:
    return {
        "strategy_id": strategy_id,
        "explanation": narrative["explanation"],
        "application": narrative["application"],
    }


CAPTAINCY_TEXT = output_of("captaincy", CAPTAINCY["narrative"])
TEMPLATE_TEXT = good_strategy()
GENERAL = [
    general("Mini-leagues are small private contests between people who know each other."),
    general("Managers who trail a rival look for players that rival does not own."),
]


def league_text(gap_sentence: str) -> Json:
    base = "/strategies/minileague"
    return {
        "strategy_id": "minileague",
        "explanation": GENERAL,
        "application": [
            specific(gap_sentence, f"{base}/verdict/summary", f"{base}/verdict/outcome"),
            specific("26 gameweeks are left to play.", f"{base}/facts/gameweeks_remaining"),
        ],
    }


@dataclass
class App:
    """The running app with a key configured, its database and its fake model."""

    client: httpx.AsyncClient
    narrator: Narrator
    claude: FakeClaude
    session: Session

    async def ask(self, path: str) -> Json:
        response = await self.client.get(f"/api/v1{LIST}/{path}")
        assert response.status_code == 200, response.text
        body: Json = response.json()
        polling = body["narrative"]["state"] == "generating"
        assert response.headers.get("Retry-After") == ("5" if polling else None)
        return body

    async def state(self, path: str) -> tuple[str, str | None]:
        narrative = (await self.ask(path))["narrative"]
        return narrative["state"], narrative["reason"]

    async def settle(self) -> None:
        async with asyncio.timeout(20):
            while self.narrator.tasks:
                await asyncio.gather(*self.narrator.tasks)

    async def generate(self, path: str, *outputs: Json) -> Json:
        """Request the strategy, let the model answer, and return the next response."""
        self.claude.replies += [message(output) for output in outputs]
        assert await self.state(path) == ("generating", None)
        await self.settle()
        assert self.claude.replies == []
        return await self.ask(path)

    async def asked(self) -> None:
        """Wait until the model has got one more request."""
        await asyncio.wait_for(self.claude.asked.wait(), 20)
        self.claude.asked.clear()


@asynccontextmanager
async def started(claude: FakeClaude, session: Session) -> AsyncIterator[App]:
    app = create_app()
    async with running(app) as client:
        yield App(client, app.state.narrator, claude, session)


@pytest.fixture
async def app(claude: FakeClaude, session: Session) -> AsyncIterator[App]:
    async with started(claude, session) as app:
        yield app


async def test_the_captaincy_example_is_served(board: None, app: App, now: datetime) -> None:
    body = await app.generate("captaincy", CAPTAINCY_TEXT)
    [row] = rows_of(app.session, "captaincy")
    written = iso(row.narrative_generated_at.astimezone(UTC))
    narrative = CAPTAINCY["narrative"] | {"generated_at": written}
    assert body == served_now(CAPTAINCY, now) | {"narrative": narrative}
    for ref in absolute_refs(body):
        resolve(ref, body)
    assert (row.explanation, row.explanation_status) == (CAPTAINCY_TEXT, NarrativeStatus.ok)
    assert (row.model, row.prompt_version) == (MODEL, prompts.PROMPT_VERSION)
    assert (row.input_tokens, row.output_tokens) == (7_500, 4_000)
    assert row.cost_usd == Decimal(USAGE_COST)
    assert row.generated_at == now - HOUR
    assert len(app.claude.requests) == 1


async def test_the_request(board: None, app: App) -> None:
    await app.generate("captaincy", CAPTAINCY_TEXT)
    [body] = app.claude.bodies()
    assert body["system"][0]["text"] == prompts.SYSTEM_PROMPT
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": DESIGN_SCHEMA}
    [user] = body["messages"]
    assert user["content"].startswith(DESIGN_TASK)
    sent, _, end = user["content"].removeprefix(DESIGN_TASK).partition("\n</facts>")
    assert end == ""
    payload = json.loads(sent)
    [row] = rows_of(app.session, "captaincy")
    assert payload == strategy_payload(row, squad_facts())
    assert payload["strategies"].keys() == {"captaincy"}
    assert len(payload["squad"]["players"]) == 11  # the options, not the bench
    assert row.explanation_input_hash == prompts.narrative_input_hash(sent, MODEL)
    assert KEY not in user["content"]


async def test_the_log_line_names_the_strategy(
    board: None, app: App, caplog: pytest.LogCaptureFixture
) -> None:
    await app.generate("captaincy", CAPTAINCY_TEXT)
    prefix = "event=narrative_generation "
    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith(prefix)]
    fields = json.loads(line.removeprefix(prefix))
    assert (fields["kind"], fields["strategy_id"], fields["status"]) == (
        "strategy",
        "captaincy",
        "ok",
    )


async def test_an_ungrounded_explanation_is_never_shown(board: None, app: App) -> None:
    wrong = copy.deepcopy(TEMPLATE_TEXT)
    wrong["application"][0]["text"] = "You own 7 of the 16 template players and lack 8."
    body = await app.generate("template", CAPTAINCY_TEXT, wrong)
    assert body["narrative"] == NO_EXPLANATION | {"reason": "rejected_grounding"}
    assert (body["facts"], body["verdict"]) == WORKED[0][1:]
    [row] = rows_of(app.session, "template")
    assert (row.explanation, row.explanation_error) == (None, "grounding:R6@2")
    # The first output was for another strategy.
    correction = app.claude.bodies()[1]["messages"][-1]["content"]
    assert "strategy_id is 'captaincy', requested 'template'" in correction


async def test_only_the_detail_starts_an_explanation(board: None, app: App) -> None:
    before = [rows_of(app.session, id_)[0].model_dump() for id_ in IDS]
    assert (await app.client.get(f"/api/v1{LIST}")).status_code == 200
    body = await app.ask("captaincy?narrative=false")
    assert body["narrative"] == NO_EXPLANATION | {"reason": "not_requested"}
    assert app.narrator.tasks == set()
    assert app.claude.requests == []
    assert [rows_of(app.session, id_)[0].model_dump() for id_ in IDS] == before

    written = await app.generate("captaincy", CAPTAINCY_TEXT)
    assert (await app.ask("captaincy?narrative=false"))["narrative"] == written["narrative"]


async def test_without_a_key_the_row_records_why(board: None, session: Session) -> None:
    assert (await detail("captaincy"))["narrative"] == NO_EXPLANATION | {"reason": "no_key"}
    [row] = rows_of(session, "captaincy")
    assert row.explanation_status == NarrativeStatus.unavailable_no_key
    [other] = rows_of(session, "template")
    assert other.explanation_status == NarrativeStatus.not_requested


async def test_a_strategy_without_league_data_is_explained_too(board: None, app: App) -> None:
    text = {
        "strategy_id": "minileague",
        "explanation": GENERAL,
        "application": [
            specific(
                "No private league is stored for GW13 yet.",
                "/strategies/minileague/verdict/summary",
                "/strategies/minileague/verdict/outcome",
            )
        ],
    }
    body = await app.generate("minileague", text)
    assert body["narrative"]["application"] == text["application"]


async def test_the_ceiling_is_shared_with_the_report(board: None, app: App) -> None:
    [report] = app.session.exec(select(Report)).all()
    report.cost_usd = Decimal("5.0000")
    app.session.commit()
    assert await app.state("captaincy") == ("absent", "ceiling_reached")
    [row] = rows_of(app.session, "captaincy")
    assert row.explanation_status == NarrativeStatus.unavailable_budget


# --- Every text stays with its own artifact ---


async def test_explanations_of_two_strategies_do_not_mix(board: None, app: App) -> None:
    app.claude.hold.clear()
    app.claude.replies = [message(TEMPLATE_TEXT), message(CAPTAINCY_TEXT)]
    assert await app.state("template") == ("generating", None)
    await app.asked()
    assert await app.state("captaincy") == ("generating", None)
    await app.asked()
    app.claude.hold.set()
    await app.settle()
    for strategy_id, text in (("template", TEMPLATE_TEXT), ("captaincy", CAPTAINCY_TEXT)):
        [row] = rows_of(app.session, strategy_id)
        assert row.explanation == text
        assert (await app.ask(strategy_id))["narrative"]["application"] == text["application"]
    [untouched] = rows_of(app.session, "chips")
    assert untouched.explanation_status == NarrativeStatus.not_requested


async def test_explanations_of_two_leagues_do_not_mix(leagues: None, app: App) -> None:
    texts = {
        9001: league_text("You trail the leader of league 9001 by 40 points."),
        9002: league_text("You lead league 9002 by 11 points."),
    }
    app.claude.hold.clear()
    for league_id, text in texts.items():
        app.claude.replies.append(message(text))
        assert await app.state(f"minileague?league_id={league_id}") == ("generating", None)
        await app.asked()
    app.claude.hold.set()
    await app.settle()
    for league_id, text in texts.items():
        [row] = rows_of(app.session, "minileague", league_id)
        assert row.explanation == text


async def test_facts_that_change_during_a_generation(
    board: None, app: App, db: AsyncSession, now: datetime
) -> None:
    app.claude.hold.clear()
    app.claude.replies = [message(CAPTAINCY_TEXT)]
    await app.state("captaincy")
    await app.asked()
    change_player(app.session, ALYSSON, ep_next=Decimal("8.0"))
    await facts_step(db, now)
    first, second = rows_of(app.session, "captaincy")
    untouched = second.model_dump()
    body = await app.ask("captaincy")
    assert (body["facts_hash"], body["narrative"]["state"]) == (second.facts_hash, "generating")
    app.claude.hold.set()
    await app.settle()
    first, second = rows_of(app.session, "captaincy")
    assert (first.explanation, first.cost_usd) == (CAPTAINCY_TEXT, Decimal(USAGE_COST))
    assert second.model_dump() == untouched

    fresh = copy.deepcopy(CAPTAINCY_TEXT)
    fresh["application"][1]["text"] = fresh["application"][1]["text"].replace("7.0", "8.0")
    body = await app.generate("captaincy", fresh)  # Alysson's points were cited: no carry-over
    assert body["narrative"]["state"] == "ok"
    assert body["narrative"]["application"] == fresh["application"]
    assert len(app.claude.requests) == 2


async def test_a_still_valid_explanation_is_carried_to_new_facts(
    board: None, app: App, db: AsyncSession, now: datetime
) -> None:
    written = await app.generate("captaincy", CAPTAINCY_TEXT)
    change_player(app.session, RAYA, form=Decimal("9.9"))  # an option no sentence cites
    await facts_step(db, now)
    body = await app.ask("captaincy")
    assert body["facts_hash"] != written["facts_hash"]
    assert body["narrative"] == written["narrative"] | {
        "state": "carried",
        "generated_at": body["narrative"]["generated_at"],
        "carried_from_generated_at": written["narrative"]["generated_at"],
    }
    first, second = rows_of(app.session, "captaincy")
    assert second.explanation_carried_from == first.id
    assert (second.input_tokens, second.output_tokens, second.cost_usd) == (0, 0, 0)
    assert len(app.claude.requests) == 1


async def test_another_leagues_explanation_is_never_carried(leagues: None, app: App) -> None:
    text = league_text("You trail the leader of league 9001 by 40 points.")
    await app.generate("minileague?league_id=9001", text)
    app.claude.replies = [message(league_text("You lead league 9002 by 11 points."))]
    assert await app.state("minileague?league_id=9002") == ("generating", None)
    await app.settle()


# --- The squad facts behind an unchanged result ---


def citing_form() -> Json:
    text = copy.deepcopy(TEMPLATE_TEXT)
    text["application"].append(specific("Haaland's form is 3.8.", f"/squad/players/{HAALAND}/form"))
    return text


async def test_a_text_that_still_holds_stays_on_its_row(
    board: None, app: App, db: AsyncSession, now: datetime
) -> None:
    """Haaland's transfers are sent with the template facts, but are not part of them."""
    written = await app.generate("template", citing_form())
    [before] = rows_of(app.session, "template")
    old_hash = before.explanation_input_hash
    change_player(app.session, HAALAND, transfers_in_event=1)
    await facts_step(db, now)
    body = await app.ask("template")
    assert (body["facts_hash"], body["squad_facts_hash"] != EXPECTED_HASH) == (
        written["facts_hash"],
        True,
    )
    assert body["narrative"] == written["narrative"]  # the same text, written when it was
    [row] = rows_of(app.session, "template")
    assert row.explanation_input_hash != old_hash
    assert row.cost_usd == Decimal(USAGE_COST)
    assert len(app.claude.requests) == 1


async def test_a_text_that_cites_changed_squad_facts_is_written_again(
    board: None, app: App, db: AsyncSession, now: datetime
) -> None:
    await app.generate("template", citing_form())
    change_player(app.session, HAALAND, form=Decimal("9.9"))
    await facts_step(db, now)
    unread = await app.ask("template?narrative=false")
    assert unread["narrative"] == NO_EXPLANATION | {"reason": "not_requested"}
    body = await app.generate("template", TEMPLATE_TEXT)
    assert body["narrative"]["application"] == TEMPLATE_TEXT["application"]
    [row] = rows_of(app.session, "template")
    assert row.cost_usd == 2 * Decimal(USAGE_COST)


async def test_squad_facts_that_change_during_a_generation(
    board: None, app: App, db: AsyncSession, now: datetime
) -> None:
    """The row is the same, so its input hash must say which facts the text was written for."""
    app.claude.hold.clear()
    app.claude.replies = [message(citing_form())]
    await app.state("template")
    await app.asked()
    change_player(app.session, HAALAND, form=Decimal("9.9"))
    await facts_step(db, now)
    assert await app.state("template") == ("generating", None)
    app.claude.hold.set()
    await app.settle()
    unread = await app.ask("template?narrative=false")
    assert unread["narrative"] == NO_EXPLANATION | {"reason": "not_requested"}
    body = await app.generate("template", TEMPLATE_TEXT)
    assert body["narrative"]["application"] == TEMPLATE_TEXT["application"]
    assert len(app.claude.requests) == 2
