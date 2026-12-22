"""The commands build the report and the strategies themselves: here no scheduler ever runs."""

import json
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fake_fpl import FakeClock, FakeFpl, ok, recorded
from ingest_rows import stored
from sqlmodel import delete
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import IngestionRun, Report, RunStatus, StrategyResult
from app.report.facts import IncompleteData

G = 15
LEAGUE = 1338122
ENTRY: dict[str, Any] = json.loads(recorded("entry_1.json"))
PAGES: list[dict[str, Any]] = [
    json.loads(recorded(f"standings_{LEAGUE}_p{page}.json")) for page in (1, 2)
]
RESULTS: list[dict[str, Any]] = [row for page in PAGES for row in page["standings"]["results"]]
SCHEDULE: list[dict[str, Any]] = json.loads(recorded("fixtures.json"))
MISSING = f"fixtures of gameweek {G + 1}"

type Command = Callable[..., Awaitable[int]]


@pytest.fixture(autouse=True)
def gameweek_15(clock: FakeClock) -> None:
    """The last gameweek for which the squads of a league are recorded."""
    clock.now -= timedelta(days=7).total_seconds()


async def built(api: httpx.AsyncClient) -> list[dict[str, Any]]:
    """The strategies, when both they and the report are served."""
    report = await api.get("/api/v1/report")
    assert (report.status_code, report.json()["gameweek"]) == (200, G + 1)
    strategies = await api.get("/api/v1/strategies")
    assert strategies.status_code == 200
    assert all(row["generated_at"] for row in strategies.json()["strategies"])
    return strategies.json()["strategies"]


async def forget_facts(db: AsyncSession) -> None:
    await db.exec(delete(Report))
    await db.exec(delete(StrategyResult))
    await db.commit()


async def test_the_report_follows_the_first_two_commands(
    command: Command, api: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    # A reference refresh is not wrong because there is no squad yet.
    assert await command(["refresh-reference"]) == 0
    assert "run refresh-entry" in capsys.readouterr().err
    assert (await api.get("/api/v1/report")).json()["error"]["code"] == "no_squad_yet"

    assert await command(["refresh-entry"]) == 0
    assert capsys.readouterr().err == ""
    await built(api)


async def test_a_reference_refresh_needs_no_entry_id(
    command: Command, environment: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    environment.delenv("DELTAXI_ENTRY_ID")
    assert await command(["refresh-reference"]) == 0
    assert "DELTAXI_ENTRY_ID" in capsys.readouterr().err


async def test_the_report_follows_a_reference_refresh(
    db: AsyncSession, command: Command, api: httpx.AsyncClient
) -> None:
    assert await command(["refresh-reference"]) == 0
    assert await command(["refresh-entry"]) == 0
    await forget_facts(db)
    assert await command(["refresh-reference", "--force"]) == 0
    await built(api)


@pytest.mark.parametrize("outcome", ["complete", "partial"])
async def test_the_strategies_follow_the_leagues(
    db: AsyncSession, command: Command, api: httpx.AsyncClient, fpl: FakeFpl, outcome: str
) -> None:
    assert await command(["refresh-reference"]) == 0
    assert await command(["refresh-entry"]) == 0
    await forget_facts(db)
    mine = next(row for row in RESULTS if row["entry"] == 1)
    rows = [row for row in RESULTS if row != mine][:2]
    sent = {"has_next": False, "page": 1, "results": [mine, *rows]}
    fpl.queue = [ok(ENTRY), ok({**PAGES[0], "standings": sent})]
    if outcome == "partial":
        fpl.queue.append(httpx.Response(404))
    status = await command(["ingest-leagues", "--league", str(LEAGUE), "--force"])
    assert status == (0 if outcome == "complete" else 1)
    tactics = [row for row in await built(api) if row["id"] == "minileague"]
    assert [row["league"]["league_id"] for row in tactics] == [LEAGUE]


async def test_facts_that_cannot_be_built_are_explained(
    db: AsyncSession,
    command: Command,
    api: httpx.AsyncClient,
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gap = ok([row for row in SCHEDULE if row["event"] != G + 1])
    fpl.queue = [ok(recorded("bootstrap-static.json")), gap]
    assert await command(["refresh-reference"]) == 0
    capsys.readouterr()

    assert await command(["refresh-entry"]) == 1
    printed = capsys.readouterr()
    assert printed.out == "entry run for gameweek 15: complete, 4 FPL requests\n"
    assert printed.err == f"no report for gameweek {G + 1}: {IncompleteData(MISSING)}\n"
    error = (await api.get("/api/v1/report")).json()["error"]
    assert (error["code"], error["details"]) == ("data_incomplete", {"missing": MISSING})

    assert await command(["refresh-reference", "--force"]) == 0
    await built(api)
    found = await stored(db, IngestionRun)
    assert [(run.status, run.error) for run in found] == [(RunStatus.complete, None)] * 3


async def test_a_failed_refresh_builds_nothing(
    db: AsyncSession, command: Command, fpl: FakeFpl
) -> None:
    assert await command(["refresh-reference"]) == 0
    assert await command(["refresh-entry"]) == 0
    await forget_facts(db)
    fpl.queue = [httpx.Response(403)]
    assert await command(["refresh-reference", "--force"]) == 1
    assert await stored(db, Report) == await stored(db, StrategyResult) == []
