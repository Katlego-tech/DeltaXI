"""The latency bench: its arithmetic, what it may send and print, and the plans it reads.

`fixtures/bench/plans.json` holds plans PostgreSQL 18.6 made for hand-written queries on the
recorded league of `test_recorded_league`, after an ANALYZE.
"""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import league_example
import pytest
from fake_claude import FakeClaude
from league_example import assert_p95_under_limit
from sqlmodel import Session, select
from test_api_report import now as now  # a fixture
from test_api_strategies import board as board  # fixtures
from test_api_strategies import leagues as leagues
from test_api_strategies import ready as ready
from test_narrative import KEY
from test_narrative import claude as claude  # fixtures
from test_strategies import default_settings  # noqa: F401  (an autouse fixture)
from test_strategy_store import rivals as rivals
from test_strategy_store import stored as stored

from app.models import NarrativeStatus, Report, StrategyResult
from scripts import bench_api
from scripts.bench_api import (
    BenchError,
    Query,
    Route,
    Scan,
    Timing,
    discover,
    explain_routes,
    label_leagues,
    measure,
    open_client,
    passed,
    percentile,
    read_plan,
    shorten,
)

FIXTURES = Path(__file__).parent / "fixtures"
PLANS: dict[str, Any] = json.loads((FIXTURES / "bench/plans.json").read_text("utf-8"))


# --- Percentiles ---


@pytest.mark.parametrize(
    ("percent", "expected"), [(5, 15), (30, 20), (40, 20), (50, 35), (95, 50), (100, 50)]
)
def test_percentile_is_the_nearest_rank(percent: int, expected: float) -> None:
    assert percentile([50, 15, 40, 20, 35], percent) == expected


def test_the_95th_of_200_is_the_190th() -> None:
    assert percentile(list(range(1, 201)), 95) == 190


def test_one_value_is_every_percentile() -> None:
    assert percentile([7.5], 50) == percentile([7.5], 95) == 7.5


# --- The verdict ---


def timing(p95: float = 199.9, **statuses: int) -> Timing:
    return Timing("report", 1.0, 2.0, p95, 900.0, statuses or {"200": 200})


@pytest.mark.parametrize(
    ("timings", "expected"),
    [
        ([timing(), timing()], True),
        ([timing(), timing(200.0)], False),
        ([timing(), timing(**{"200": 199, "503": 1})], False),
        ([timing(**{"404": 200})], False),
        ([], False),
    ],
)
def test_it_passes_only_when_every_route_is_fast_and_answers_200(
    timings: list[Timing], expected: bool
) -> None:
    assert passed(timings) is expected


# --- Labels ---


def test_leagues_are_labelled_by_size_and_never_by_name_or_id() -> None:
    def league(league_id: int, entries: int | None, *, analysed: bool = True) -> dict[str, Any]:
        return {
            "league_id": league_id,
            "name": f"Secret {league_id}",
            "analysed": analysed,
            "expected_entries": entries,
        }

    labels = label_leagues(
        [league(5551, 6), league(5552, 11), league(5553, None, analysed=False), league(5554, 6)]
    )
    assert labels == {
        5552: "league 1 (11 entries)",
        5551: "league 2 (6 entries)",
        5554: "league 3 (6 entries)",
    }


# --- What is sent ---


def example(name: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIXTURES / f"api/{name}.json").read_text("utf-8"))
    return body


class FakeApi:
    """Answers with the recorded example bodies and remembers what was asked."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status: dict[str, int] = {}
        strategies = example("strategies")
        for item in strategies["strategies"]:
            if item["strategy_id"] == "minileague":
                item["league_id"], item["league_name"] = 900, "Invented league 900"
        self.bodies = {
            "/api/v1/me": example("me"),
            "/api/v1/leagues": example("leagues"),
            "/api/v1/strategies": strategies,
            "/api/v1/leagues/900/differentials": example("league-differentials"),
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        return httpx.Response(self.status.get(path, 200), json=self.bodies.get(path, {}))

    def client(self) -> httpx.Client:
        return open_client("http://api.test", httpx.MockTransport(self.handle))


ROUTES = {
    "report": "/api/v1/report",
    "strategies": "/api/v1/strategies",
    "strategy template": "/api/v1/strategies/template",
    "strategy differentials": "/api/v1/strategies/differentials",
    "strategy fixture_swings": "/api/v1/strategies/fixture_swings",
    "strategy captaincy": "/api/v1/strategies/captaincy",
    "strategy chips": "/api/v1/strategies/chips",
    "strategy minileague, league 1 (4 entries)": "/api/v1/strategies/minileague",
    "leagues": "/api/v1/leagues",
    "overview, league 1 (4 entries)": "/api/v1/leagues/900/overview",
    "differentials, league 1 (4 entries)": "/api/v1/leagues/900/differentials",
    "rival squad, league 1 (4 entries)": "/api/v1/leagues/900/entries/102/squad",
    "me": "/api/v1/me",
    "player in my squad": "/api/v1/players/1",
}


def test_every_route_is_found_and_none_can_start_a_generation() -> None:
    api = FakeApi()
    with api.client() as client:
        routes = discover(client).routes
        for route in routes:
            measure(client, route, requests=2, warmup=1)
    assert {route.label: route.path for route in routes} == ROUTES
    assert {request.url.path for request in api.requests} == set(ROUTES.values())
    for request in api.requests:
        assert request.method == "GET"
        assert request.url.params["narrative"] == "false"
    details = [r for r in api.requests if r.url.path.endswith("/minileague")]
    assert {r.url.params["league_id"] for r in details} == {"900"}


def test_a_league_without_a_rival_squad_is_still_measured() -> None:
    api = FakeApi()
    api.status["/api/v1/leagues/900/differentials"] = 409
    with api.client() as client:
        labels = {route.label for route in discover(client).routes}
    assert labels == ROUTES.keys() - {"rival squad, league 1 (4 entries)"}


def test_the_warmup_is_not_measured() -> None:
    api = FakeApi()
    with api.client() as client:
        result = measure(client, Route("me", "me", "/api/v1/me"), requests=5, warmup=3)
    assert len(api.requests) == 8
    assert result.statuses == {"200": 5}
    assert 0 < result.min_ms <= result.p50_ms <= result.p95_ms <= result.max_ms


def run_main(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, str]:
    monkeypatch.setattr(bench_api, "open_client", lambda base_url: api.client())
    code = bench_api.main(["--requests", "3", "--warmup", "0", *args])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.mark.parametrize("args", [(), ("--json",)])
def test_the_output_names_nobody(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    code, output = run_main(FakeApi(), monkeypatch, capsys, *args)
    assert code == 0
    assert "overview, league 1 (4 entries)" in output
    for name in ("Invented", "Synthetic", "Raya", "/api/v1/"):
        assert name not in output
    for league_or_manager in (900, 102):  # not as the decimals of a time
        assert not re.search(rf"(?<![\d.]){league_or_manager}(?!\d)", output)


def test_json_output_can_be_read_back(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, output = run_main(FakeApi(), monkeypatch, capsys, "--json")
    body = json.loads(output)
    assert body["passed"] is True
    assert body["queries"] is None  # no database was given
    assert [route["label"] for route in body["routes"]] == list(ROUTES)
    assert body["routes"][0]["statuses"] == {"200": 3}


def test_a_failing_route_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = FakeApi()
    api.status["/api/v1/leagues/900/overview"] = 503
    code, output = run_main(api, monkeypatch, capsys)
    assert code == 1
    assert "503 x3" in output


def test_an_api_without_data_is_an_error_not_a_pass(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = FakeApi()
    api.status["/api/v1/me"] = 404
    api.bodies["/api/v1/me"] = {"error": {"code": "no_squad_yet", "message": "entry 77 unknown"}}
    code, output = run_main(api, monkeypatch, capsys)
    assert code == 1
    assert "404 no_squad_yet" in output
    assert "77" not in output


# --- Plans ---


@pytest.mark.parametrize(
    ("name", "scans"),
    [
        ("index_scan", [Scan("gameweekpick", "gameweekpick_pkey")]),
        ("bitmap_scan", [Scan("gameweekpick", "ix_gameweekpick_gameweek_manager_id")]),
        ("seq_scan", [Scan("player", None)]),
        ("join", [Scan("player", "player_pkey"), Scan("team", None)]),
        ("subquery", [Scan("leagueentry", None)]),
    ],
)
def test_the_scans_of_a_recorded_plan(name: str, scans: list[Scan]) -> None:
    assert read_plan(PLANS[name]) == scans


def test_a_sequential_scan_is_flagged_only_on_a_large_table() -> None:
    query = Query("FROM a", ("report",), (Scan("a", None, 1001), Scan("b", None, 1000)))
    assert query.large_scans == (Scan("a", None, 1001),)
    assert Query("FROM a", ("report",), (Scan("a", "a_pkey"),)).large_scans == ()


def test_shortened_sql_keeps_the_conditions_and_no_columns() -> None:
    sql = (
        "SELECT player.id, team.short_name \nFROM player JOIN team ON team.id = player.team_id "
        "\nWHERE player.id IN (%(id_1_1)s::INTEGER, %(id_1_2)s::INTEGER) "
        "AND player.at <= %(at_1)s::TIMESTAMP WITH TIME ZONE ORDER BY player.id"
    )
    assert shorten(sql) == (
        "FROM player JOIN team ON team.id = player.team_id "
        "WHERE player.id IN (?) AND player.at <= ? ORDER BY player.id"
    )


REPORT = Route("report", "report", "/api/v1/report")
CAPTAINCY = Route("strategy", "strategy captaincy", "/api/v1/strategies/captaincy")


async def test_the_app_s_own_queries_are_explained(leagues: None, database_url: str) -> None:
    overview = Route("overview", "overview, league 1", "/api/v1/leagues/9001/overview")
    queries = await explain_routes(database_url, [REPORT, CAPTAINCY, overview], size_cap=100)
    by_table = {scan.table: query for query in queries for scan in query.scans}
    assert by_table["report"].routes == ("report", "strategy")
    assert by_table["strategyresult"].routes == ("strategy",)
    # Without a snapshot the overview is computed from the picks: the slowest path is explained.
    assert "overview" in by_table["gameweekpick"].routes
    for query in queries:
        assert query.scans
        for scan in query.scans:
            assert (scan.rows is None) == (scan.index is not None)
    assert len({(query.sql, frozenset(query.scans)) for query in queries}) == len(queries)


async def test_explaining_writes_nothing_and_never_calls_the_model(
    leagues: None,
    database_url: str,
    session: Session,
    environment: pytest.MonkeyPatch,
    claude: FakeClaude,
) -> None:
    environment.setenv("ANTHROPIC_API_KEY", KEY)
    environment.setenv("DELTAXI_SCHEDULER_ENABLED", "true")
    environment.setenv("DELTAXI_ENTRY_ID", "1")
    await explain_routes(database_url, [REPORT, CAPTAINCY], size_cap=100)
    assert claude.requests == []
    reports = session.exec(select(Report.summary_status)).all()
    results = session.exec(select(StrategyResult.explanation_status)).all()
    assert Counter([*reports, *results]).keys() == {NarrativeStatus.not_requested}


async def test_the_database_itself_refuses_a_write(
    leagues: None, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Were a generation ever asked for, recording it would fail before anything is stored."""
    monkeypatch.setattr(bench_api, "NO_GENERATION", {"narrative": "true"})
    with pytest.raises(BenchError, match="500"):
        await explain_routes(database_url, [REPORT], size_cap=100)


async def test_another_database_is_noticed(leagues: None, database_url: str) -> None:
    unknown = Route("overview", "overview, league 1", "/api/v1/leagues/7/overview")
    with pytest.raises(BenchError, match="404 league_not_found"):
        await explain_routes(database_url, [unknown], size_cap=100)


# --- The limit the other test files check ---


@pytest.mark.parametrize(
    ("runs", "expected_runs"), [([69.0], 1), ([212.0, 69.0], 2)], ids=["fast", "one busy moment"]
)
async def test_one_slow_run_is_measured_again(
    monkeypatch: pytest.MonkeyPatch, runs: list[float], expected_runs: int
) -> None:
    measured = fake_runs(monkeypatch, runs)
    await assert_p95_under_limit("/me")
    assert len(measured) == expected_runs


async def test_a_route_that_is_slow_twice_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_runs(monkeypatch, [212.0, 200.0])
    with pytest.raises(AssertionError, match=r"/me p95: 212\.0 ms, 200\.0 ms"):
        await assert_p95_under_limit("/me")


def fake_runs(monkeypatch: pytest.MonkeyPatch, runs: list[float]) -> list[str]:
    measured: list[str] = []

    async def next_run(path: str) -> float:
        measured.append(path)
        return runs[len(measured) - 1]

    monkeypatch.setattr(league_example, "p95_ms", next_run)
    monkeypatch.setattr(league_example, "PAUSE_SECONDS", 0)
    return measured
