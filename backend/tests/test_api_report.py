"""GET /api/v1/report and the stored rows behind it, on the worked example of the report design.

The squad and its manager-level numbers are constructed (see `test_report_facts`). The narrative
sentences in `fixtures/api/report.json` were written for the design; no model produced them.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from conftest import running
from fake_claude import MODEL, FakeClaude, message
from league_example import NoFplCalls, assert_envelope, assert_error, get, p95_ms
from pydantic import BaseModel
from sqlalchemy import delete
from sqlmodel import Session, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from test_grounding import good_report
from test_report_facts import (
    EXPECTED_HASH,
    GW,
    ME,
    TOUGH_RUN_FDR,
    G,
    entry_run,
    store,
    worked_rows,
)

from app.api.report import ReportResponse
from app.db import create_engine, open_session
from app.main import create_app
from app.models import (
    Gameweek,
    IngestionRun,
    Manager,
    NarrativeStatus,
    PlayerGameweekSnapshot,
    Position,
    Report,
    RunKind,
    RunStatus,
)
from app.narrative.prompts import PROMPT_VERSION, narrative_input_hash, serialise
from app.narrative.report_summary import report_payload
from app.report.facts import IncompleteData, SquadFacts
from app.snapshots import refresh_report

REPORT = "/report"
EXAMPLE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/api/report.json").read_text("utf-8")
)
HOUR = timedelta(hours=1)
NO_TEXT = {
    "state": "absent",
    "generated_at": None,
    "model": None,
    "carried_from_generated_at": None,
    "poll_after_seconds": None,
    "sentences": None,
}


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
async def writer(environment: pytest.MonkeyPatch, database_url: str) -> AsyncIterator[AsyncSession]:
    """The session the refresh job writes with."""
    engine = create_engine(database_url)
    async with open_session(engine) as session:
        yield session
    await engine.dispose()


def store_squad(
    session: Session, now: datetime, *, passed: int = G, reference_age: timedelta = HOUR
) -> None:
    """The worked squad, fetched in the last hours, with `passed` deadlines behind us."""
    rows = worked_rows()
    for snapshot in rows.snapshots.values():
        snapshot.captured_at = now - HOUR
    for fixture in rows.fixtures:
        fixture.updated_at = now - HOUR
    store(session, replace(rows, picks_fetched_at=now - 3 * HOUR))
    set_deadlines(session, now, passed)
    add_run(session, now - reference_age, kind=RunKind.reference, target_id=None)


def set_deadlines(session: Session, now: datetime, passed: int) -> None:
    for gameweek in session.exec(select(Gameweek)):
        gameweek.deadline_time = now + timedelta(days=7 * (gameweek.id - passed) - 3)
    session.commit()


def add_run(session: Session, finished_at: datetime, **columns: Any) -> None:
    run = {"started_at": finished_at - timedelta(seconds=30), "finished_at": finished_at, **columns}
    session.add(entry_run(**run))
    session.commit()


async def refresh(writer: AsyncSession, generated_at: datetime, gw: int = GW) -> Report:
    report = await refresh_report(
        writer, ME, gw, tough_run_fdr=TOUGH_RUN_FDR, generated_at=generated_at
    )
    await writer.commit()
    return report


def stored_reports(session: Session) -> list[Report]:
    session.expire_all()
    return list(session.exec(select(Report).order_by(col(Report.generated_at))))


@pytest.fixture
async def report(session: Session, writer: AsyncSession, now: datetime) -> Report:
    """The stored report for gameweek 13, as the refresh job leaves it."""
    store_squad(session, now)
    return await refresh(writer, now - HOUR)


# --- The response ---


def assert_json_types(value: Any, dumped: Any) -> None:
    """By schema type at every depth: decimals are strings, integers are numbers, no floats."""
    assert not isinstance(dumped, float)
    if isinstance(value, BaseModel):
        value = {name: getattr(value, name) for name in type(value).model_fields}
    if isinstance(value, Mapping):
        for key, item in value.items():
            assert_json_types(item, dumped[key])
    elif isinstance(value, list):
        for item, dumped_item in zip(value, dumped, strict=True):
            assert_json_types(item, dumped_item)
    elif isinstance(value, Decimal):
        assert dumped == str(value)
    elif isinstance(value, Position):
        assert dumped == value.name
    elif isinstance(value, int):
        assert type(dumped) is type(value)


def test_design_example_round_trips() -> None:
    response = ReportResponse.model_validate(EXAMPLE)
    assert response.model_dump(mode="json") == EXAMPLE
    assert_json_types(response, EXAMPLE)


async def test_the_stored_report_is_served(report: Report, now: datetime) -> None:
    response = await get(REPORT)
    body = response.json()

    assert response.status_code == 200
    assert_envelope(body)
    assert_json_types(ReportResponse.model_validate(body), body)
    assert body == EXAMPLE | {
        "generated_at": iso(now - HOUR),
        "facts": EXAMPLE["facts"]
        | {
            "source": {
                "bootstrap_fetched_at": iso(now - HOUR),
                "fixtures_fetched_at": iso(now - HOUR),
                "picks_fetched_at": iso(now - 3 * HOUR),
            }
        },
        "narrative": NO_TEXT | {"reason": "no_key"},
    }
    assert (body["gameweek"], body["squad_as_of_gameweek"]) == (13, 12)


def resolve(pointer: str, body: Any) -> Any:
    """An absolute pointer: `/squad` is the response's `facts`, `/counts` its own `counts`."""
    root, *path = pointer.removeprefix("/").split("/")
    value = body[{"squad": "facts", "counts": "counts"}[root]]
    for part in path:
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def absolute_refs(body: Any) -> Iterator[str]:
    for flag in body["facts"]["flags"]:
        yield from ("/squad" + ref for ref in flag["fact_refs"])
    for sentence in body["narrative"]["sentences"] or []:
        yield from sentence["fact_refs"]


async def test_every_fact_ref_resolves(report: Report) -> None:
    for body in (EXAMPLE, (await get(REPORT)).json()):
        refs = list(absolute_refs(body))
        assert len(refs) >= 32  # 4 availability flags with 3 refs, 5 tough runs with 4
        for ref in refs:
            resolve(ref, body)
    assert resolve("/squad/players/504/status", EXAMPLE) == "d"
    assert resolve("/counts/flags_by_kind/tough_run", EXAMPLE) == 5


async def test_a_requested_gameweek_is_served_from_its_row(report: Report) -> None:
    default = (await get(REPORT)).json()
    assert (await get(f"{REPORT}?gw=13")).json()["facts_hash"] == default["facts_hash"]


async def test_no_request_reaches_fpl(report: Report) -> None:
    app = create_app()
    app.state.fpl_client = NoFplCalls()
    async with running(app) as client:
        assert (await client.get(f"/api/v1{REPORT}")).status_code == 200


async def test_p95_is_under_200_ms(report: Report) -> None:
    p95 = await p95_ms(REPORT)
    print(f"report p95: {p95:.1f} ms")
    assert p95 < 200


# --- The narrative block, without a model ---


async def test_without_a_key_the_row_records_why(report: Report, session: Session) -> None:
    assert report.summary_status == NarrativeStatus.not_requested
    assert (await get(REPORT)).json()["narrative"] == NO_TEXT | {"reason": "no_key"}
    [row] = stored_reports(session)
    assert row.summary_status == NarrativeStatus.unavailable_no_key
    assert (row.facts_hash, row.generated_at) == (report.facts_hash, report.generated_at)


async def test_narrative_false_reads_the_row_and_changes_nothing(
    report: Report, session: Session
) -> None:
    not_requested = NO_TEXT | {"reason": "not_requested"}
    assert (await get(f"{REPORT}?narrative=false")).json()["narrative"] == not_requested
    assert stored_reports(session)[0].summary_status == NarrativeStatus.not_requested

    await get(REPORT)  # leaves unavailable_no_key
    assert (await get(f"{REPORT}?narrative=false")).json()["narrative"] == not_requested
    assert stored_reports(session)[0].summary_status == NarrativeStatus.unavailable_no_key


# --- The narrative block, with a model ---


@pytest.fixture
def claude(environment: pytest.MonkeyPatch) -> FakeClaude:
    """A configured key and a model that no test may call without scripting its reply."""
    environment.setenv("ANTHROPIC_API_KEY", "configured-for-this-test")
    fake = FakeClaude()
    fake.install(environment)
    return fake


async def test_the_first_request_starts_a_summary_and_a_later_one_serves_it(
    claude: FakeClaude, report: Report
) -> None:
    claude.replies = [message(good_report())]
    app = create_app()
    async with running(app) as client:
        first = await client.get(f"/api/v1{REPORT}")
        assert first.json()["narrative"] == NO_TEXT | {
            "state": "generating",
            "reason": None,
            "poll_after_seconds": 5,
        }
        assert first.headers["Retry-After"] == "5"
        assert first.json()["status"] == "complete"
        await asyncio.gather(*app.state.narrator.tasks)
        second = await client.get(f"/api/v1{REPORT}")
    body = second.json()
    assert body["narrative"]["state"] == "ok"
    assert "Retry-After" not in second.headers
    assert body["facts_hash"] == first.json()["facts_hash"]
    assert body["facts"] == first.json()["facts"]
    for ref in absolute_refs(body):
        resolve(ref, body)


def store_outcome(session: Session, status: NarrativeStatus, **columns: Any) -> Report:
    """Leave the newest row as a generation for its facts would have."""
    row = stored_reports(session)[-1]
    payload = report_payload(SquadFacts.model_validate(row.facts))
    row.narrative_input_hash = narrative_input_hash(serialise(payload), MODEL)
    row.prompt_version = PROMPT_VERSION
    row.summary_status = status
    row.narrative_generated_at = datetime.now(UTC)
    for name, value in columns.items():
        setattr(row, name, value)
    session.commit()
    return row


@pytest.mark.parametrize(
    ("status", "block"),
    [
        ("generating", {"state": "generating", "reason": None, "poll_after_seconds": 5}),
        ("unavailable_api_error", {"reason": "api_error"}),
        ("unavailable_refused", {"reason": "refused"}),
        ("rejected_grounding", {"reason": "rejected_grounding"}),
    ],
)
async def test_a_stored_outcome_is_served_without_a_call(
    claude: FakeClaude, report: Report, session: Session, status: str, block: dict[str, Any]
) -> None:
    store_outcome(session, NarrativeStatus(status))
    response = await get(REPORT)
    assert response.json()["narrative"] == NO_TEXT | block
    assert response.json()["status"] == "complete"
    assert response.headers.get("Retry-After") == ("5" if status == "generating" else None)
    assert claude.requests == []


async def test_the_spend_ceiling_is_served_without_a_call(
    claude: FakeClaude, report: Report, session: Session
) -> None:
    store_outcome(session, NarrativeStatus.not_requested, cost_usd=Decimal("5.0000"))
    assert (await get(REPORT)).json()["narrative"] == NO_TEXT | {"reason": "ceiling_reached"}
    assert claude.requests == []


async def test_a_stored_and_a_carried_summary_say_when_they_were_written(
    claude: FakeClaude, report: Report, session: Session, writer: AsyncSession, now: datetime
) -> None:
    written = {"summary": good_report(), "model": MODEL, "narrative_generated_at": now - HOUR}
    source = store_outcome(session, NarrativeStatus.ok, **written)
    stored = {
        "state": "ok",
        "reason": None,
        "generated_at": iso(now - HOUR),
        "model": MODEL,
        "sentences": good_report()["sentences"],
    }
    assert (await get(REPORT)).json()["narrative"] == NO_TEXT | stored

    raya = session.get_one(PlayerGameweekSnapshot, (1, GW))
    raya.form = Decimal("9.9")  # in no sentence
    session.commit()
    writer.expire_all()
    await refresh(writer, now)
    narrative = (await get(REPORT)).json()["narrative"]
    carried_at = datetime.fromisoformat(narrative["generated_at"])
    assert carried_at >= now
    assert narrative == NO_TEXT | stored | {
        "state": "carried",
        "generated_at": iso(carried_at),
        "carried_from_generated_at": iso(now - HOUR),
    }
    assert stored_reports(session)[-1].summary_carried_from == source.id
    assert claude.requests == []


# --- Stale ---


async def stale_of(path: str = REPORT, **options: Any) -> dict[str, Any]:
    body = (await get(path, **options)).json()
    assert_envelope(body)
    assert body["status"] == "stale"
    assert body["partial"] is None
    return body["stale"]


def assert_age(stale: dict[str, Any], since: datetime) -> None:
    assert stale["since"] == iso(since)
    assert 0 <= (datetime.now(UTC) - since).total_seconds() - stale["age_seconds"] < 5


async def test_upstream_down_is_stale(report: Report, now: datetime) -> None:
    stale = await stale_of(upstream_down=True)
    assert (stale["reason"], stale["last_error"]) == ("upstream_down", None)
    assert_age(stale, now - 3 * HOUR)  # the entry run is the older of the two


@pytest.mark.parametrize(
    "columns", [{}, {"kind": RunKind.reference, "target_id": None}], ids=["entry", "reference"]
)
async def test_a_failed_refresh_is_stale(
    report: Report, session: Session, now: datetime, columns: dict[str, Any]
) -> None:
    add_run(session, now, status=RunStatus.failed, error="FPL is down", **columns)
    stale = await stale_of()
    assert (stale["reason"], stale["last_error"]) == ("refresh_failed", "FPL is down")
    assert_age(stale, now - 3 * HOUR)


async def test_a_failure_that_was_retried_is_not_stale(
    report: Report, session: Session, now: datetime
) -> None:
    add_run(session, now - 4 * HOUR, status=RunStatus.failed, error="FPL is down")
    assert (await get(REPORT)).json()["status"] == "complete"


async def test_after_a_deadline_the_last_report_waits_for_the_new_squad(
    report: Report, session: Session, now: datetime
) -> None:
    set_deadlines(session, now, passed=GW)
    response = await get(REPORT)
    assert response.json()["gameweek"] == 13
    assert response.json()["squad_as_of_gameweek"] == 12
    stale = await stale_of()
    assert (stale["reason"], stale["last_error"]) == ("awaiting_ingest", None)
    assert_age(stale, now - 3 * HOUR)

    # A failed attempt for the new gameweek is still a wait, not a failed refresh of this squad.
    add_run(session, now, gameweek=GW, status=RunStatus.failed, error="picks are not available")
    assert (await stale_of())["reason"] == "awaiting_ingest"


async def test_the_wait_is_dated_from_the_last_squad_not_from_the_oldest_run(
    report: Report, session: Session, now: datetime
) -> None:
    for run in session.exec(select(IngestionRun).where(IngestionRun.kind == RunKind.reference)):
        run.started_at = now - 5 * HOUR - timedelta(seconds=30)
        run.finished_at = now - 5 * HOUR
    session.commit()
    set_deadlines(session, now, passed=GW)
    stale = await stale_of()
    assert stale["reason"] == "awaiting_ingest"
    assert_age(stale, now - 3 * HOUR)  # the entry run, though the reference run is older


@pytest.mark.parametrize(("hours", "status"), [(23, "complete"), (25, "stale")])
async def test_player_data_older_than_a_day_is_overdue(
    session: Session, writer: AsyncSession, now: datetime, hours: int, status: str
) -> None:
    store_squad(session, now)
    for snapshot in session.exec(select(PlayerGameweekSnapshot)):
        snapshot.captured_at = now - hours * HOUR
    session.commit()
    await refresh(writer, now)
    body = (await get(REPORT)).json()
    assert body["status"] == status
    assert (body["stale"] or {"reason": None})["reason"] == (
        "refresh_overdue" if status == "stale" else None
    )


async def test_the_first_reason_that_applies_wins(
    report: Report, session: Session, now: datetime
) -> None:
    set_deadlines(session, now, passed=GW)
    add_run(session, now, status=RunStatus.failed, error="FPL is down")
    assert (await stale_of())["reason"] == "refresh_failed"
    assert (await stale_of(upstream_down=True))["reason"] == "upstream_down"


# --- Errors ---


def next_deadline(session: Session, gameweek: int) -> str:
    return iso(session.get_one(Gameweek, gameweek).deadline_time.astimezone(UTC))


async def test_season_start_has_no_squad(session: Session, writer: Any, now: datetime) -> None:
    store_squad(session, now, passed=0)
    for path in (REPORT, f"{REPORT}?gw=1"):
        assert_error(
            await get(path),
            404,
            "no_squad_yet",
            reason="season_not_started",
            last_error=None,
            next_deadline_time=next_deadline(session, 1),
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
    session: Session, writer: Any, now: datetime, error: str | None, reason: str
) -> None:
    for number, days in ((12, -1), (13, 6)):
        session.add(
            Gameweek(
                id=number,
                name=f"Gameweek {number}",
                deadline_time=now + timedelta(days=days),
                is_previous=False,
                is_current=False,
                is_next=False,
                finished=False,
                data_checked=False,
                updated_at=now,
            )
        )
    session.commit()
    if error is not None:
        add_run(session, now, status=RunStatus.failed, error=error)
    assert session.exec(select(Manager)).first() is None
    assert_error(
        await get(REPORT),
        404,
        "no_squad_yet",
        reason=reason,
        last_error=error,
        next_deadline_time=next_deadline(session, 13),
    )


async def test_after_the_last_deadline_there_is_no_next_report(
    report: Report, session: Session, now: datetime
) -> None:
    set_deadlines(session, now, passed=38)
    assert_error(await get(REPORT), 404, "season_complete", gameweek=38)
    assert (await get(f"{REPORT}?gw=13")).status_code == 200


async def test_a_gameweek_without_a_report(report: Report) -> None:
    assert_error(await get(f"{REPORT}?gw=12"), 404, "no_report", gameweek=12)
    assert_error(await get(f"{REPORT}?gw=14"), 404, "no_report", gameweek=14)


@pytest.mark.parametrize("path", [REPORT, f"{REPORT}?gw=13"])
async def test_a_report_that_is_not_built_yet(
    session: Session, writer: Any, now: datetime, path: str
) -> None:
    store_squad(session, now)
    response = await get(path)
    assert_error(response, 503, "data_not_ready", what="report for gameweek 13")
    assert response.headers["Retry-After"] == "10"
    assert stored_reports(session) == []  # a GET never builds facts


async def test_a_report_that_could_not_be_built(
    session: Session, writer: AsyncSession, now: datetime
) -> None:
    store_squad(session, now)
    session.execute(
        delete(PlayerGameweekSnapshot).where(col(PlayerGameweekSnapshot.player_id) == 1)
    )
    session.commit()
    with pytest.raises(IncompleteData) as raised:
        await refresh(writer, now)
    # The refresh job records the error on its run.
    add_run(session, now, kind=RunKind.reference, target_id=None, error=str(raised.value))
    assert_error(
        await get(REPORT), 503, "data_incomplete", missing="snapshot of player 1 for gameweek 13"
    )


@pytest.mark.parametrize(
    ("query", "param"),
    [
        ("gw=0", "gw"),
        ("gw=39", "gw"),
        ("gw=abc", "gw"),
        ("narrative=perhaps", "narrative"),
        ("narrative=1", "narrative"),
        ("narrative=yes", "narrative"),
        ("narrative=True", "narrative"),
    ],
)
async def test_invalid_parameters(environment: pytest.MonkeyPatch, query: str, param: str) -> None:
    response = await get(f"{REPORT}?{query}")
    error = response.json()["error"]
    assert (response.status_code, error["code"]) == (422, "validation_error")
    assert [(e["param"], e["location"]) for e in error["details"]["errors"]] == [(param, "query")]


async def test_the_database_is_down(environment: pytest.MonkeyPatch) -> None:
    # Port 1 is privileged and unused, so connecting to it is refused at once.
    environment.setenv("DELTAXI_DATABASE_URL", "postgresql+psycopg://127.0.0.1:1/x")
    assert_error(await get(REPORT), 503, "db_unavailable")


# --- The facts step of the refresh job ---


async def test_unchanged_facts_keep_their_row_and_its_narrative(
    report: Report, session: Session, writer: AsyncSession, now: datetime
) -> None:
    await get(REPORT)  # the row now says unavailable_no_key
    for snapshot in session.exec(select(PlayerGameweekSnapshot)):
        snapshot.captured_at = now
    session.commit()
    writer.expire_all()

    await refresh(writer, now)

    [row] = stored_reports(session)
    assert row.id == report.id
    assert row.facts_hash == EXPECTED_HASH
    assert row.generated_at == now - HOUR  # when these facts were built
    assert row.facts["source"]["bootstrap_fetched_at"] == iso(now)  # when they were last confirmed
    assert row.summary_status == NarrativeStatus.unavailable_no_key


async def test_changed_facts_are_served_from_a_new_row_and_back(
    report: Report, session: Session, writer: AsyncSession, now: datetime
) -> None:
    vuskovic = session.get_one(PlayerGameweekSnapshot, (504, GW))
    before = vuskovic.news
    for minutes, news in ((30, "Ankle injury - 50% chance of playing"), (20, before)):
        vuskovic.news = news
        session.commit()
        writer.expire_all()
        built_at = now - timedelta(minutes=minutes)
        await refresh(writer, built_at)
        body = (await get(REPORT)).json()
        assert body["facts"]["players"]["504"]["news"] == news
        assert body["generated_at"] == iso(built_at)
    assert body["facts_hash"] == EXPECTED_HASH
    assert len(stored_reports(session)) == 2  # one row per distinct facts
