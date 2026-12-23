"""T025: generating the report summary, with Claude faked at the SDK's HTTP transport.

The squad is the worked example of the report design and the sentences are those of the narrative
design; no model produced them. Money amounts follow from the fake's token counts.
"""

import asyncio
import copy
import json
import logging
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import httpx2
import pytest
from conftest import BACKEND, running
from fake_claude import MODEL, THINKING, USAGE, USAGE_COST, FakeClaude, failure, message, refusal
from sqlmodel import Session, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from test_api_report import refresh, store_squad, stored_reports
from test_grounding import HAALAND, general, good_report, load, specific
from test_report_facts import GW, ME, G

from app.config import Settings
from app.db import create_engine, open_session
from app.main import create_app
from app.models import (
    NarrativeStatus,
    PlayerGameweekSnapshot,
    PlayerStatus,
    Report,
    StrategyResult,
)
from app.narrative import prompts
from app.narrative.client import Narrator
from app.narrative.grounding import validate
from app.narrative.on_demand import cites_unchanged_facts, read_catalogue
from app.narrative.report_summary import narrative_block, report_payload
from app.report.facts import SquadFacts

type Json = dict[str, Any]

GOOD = good_report()
UNGROUNDED: Json = copy.deepcopy(GOOD)
UNGROUNDED["sentences"][4] = specific("Haaland's form is 4.6.", f"{HAALAND}/form")
VIOLATION = "number token='4.6' matches no value at this sentence's fact_refs"
HOUR = timedelta(hours=1)
KEY = "configured-for-this-test"


@dataclass
class App:
    """The running app with a key configured, its database and its fake model."""

    client: httpx.AsyncClient
    narrator: Narrator
    claude: FakeClaude
    session: Session

    async def narrative(self, query: str = "") -> Json:
        response = await self.client.get(f"/api/v1/report{query}")
        assert response.status_code == 200
        narrative: Json = response.json()["narrative"]
        polling = narrative["state"] == "generating"
        assert response.headers.get("Retry-After") == ("5" if polling else None)
        assert narrative["poll_after_seconds"] == (5 if polling else None)
        return narrative

    async def state(self) -> tuple[str, str | None]:
        narrative = await self.narrative()
        return narrative["state"], narrative["reason"]

    async def settle(self) -> None:
        """Wait for the background generations to end."""
        async with asyncio.timeout(20):
            while self.narrator.tasks:
                await asyncio.gather(*self.narrator.tasks)

    async def generate(self, *replies: httpx2.Response | Exception) -> Report:
        """Request the report, let the model answer, and return the newest row."""
        self.claude.replies += replies
        assert await self.state() == ("generating", None)
        await self.settle()
        assert self.claude.replies == []
        return self.row()

    def row(self) -> Report:
        return stored_reports(self.session)[-1]

    def edit(self, **columns: Any) -> None:
        row = self.row()
        for name, value in columns.items():
            setattr(row, name, value)
        self.session.commit()


@pytest.fixture
def claude(environment: pytest.MonkeyPatch) -> FakeClaude:
    environment.setenv("ANTHROPIC_API_KEY", KEY)
    fake = FakeClaude()
    fake.install(environment)
    return fake


@asynccontextmanager
async def started(claude: FakeClaude, session: Session) -> AsyncIterator[App]:
    """The app under the environment as it is now."""
    app = create_app()
    async with running(app) as client:
        yield App(client, app.state.narrator, claude, session)


@pytest.fixture
async def writer(claude: FakeClaude, database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_engine(database_url)
    async with open_session(engine) as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def report(session: Session, writer: AsyncSession) -> Report:
    now = datetime.now(UTC).replace(microsecond=0)
    store_squad(session, now)
    return await refresh(writer, now - HOUR)


@pytest.fixture
async def app(report: Report, claude: FakeClaude, session: Session) -> AsyncIterator[App]:
    async with started(claude, session) as app:
        yield app


async def change_facts(app: App, writer: AsyncSession, element_id: int, **columns: Any) -> None:
    """A refresh that finds new values for one player, and so a new facts hash."""
    snapshot = app.session.get_one(PlayerGameweekSnapshot, (element_id, GW))
    for name, value in columns.items():
        setattr(snapshot, name, value)
    app.session.commit()
    writer.expire_all()
    await refresh(writer, datetime.now(UTC))


# --- The payload, its hash and the prompts ---


@pytest.fixture
def facts() -> SquadFacts:
    return SquadFacts.model_validate(load("api/report.json")["facts"])


def test_payload_is_the_worked_one_plus_the_manager_level_fields(facts: SquadFacts) -> None:
    payload = report_payload(facts)
    squad = payload["squad"]
    assert (squad.pop("bank"), squad.pop("squad_value")) == (facts.bank, facts.squad_value)
    assert squad.pop("overall_rank") == facts.overall_rank
    assert squad.pop("chips_available") == ["wildcard", "freehit", "bboost", "3xc"]
    assert payload == load("narrative/worked_payload.json")


def keys(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        yield from value
    for item in value.values() if isinstance(value, dict) else value:
        if isinstance(item, dict | list):
            yield from keys(item)


def test_payload_leaves_out_identity_timestamps_and_prices_paid(facts: SquadFacts) -> None:
    found = set(keys(report_payload(facts)))
    excluded = {"manager_id", "source", "news_added", "kickoff_time", "fixture_id"}
    assert found.isdisjoint(excluded | {"opponent_team_id", "holdings"})
    assert not [key for key in found if "free" in key or "transfers_available" in key]
    unranked = report_payload(facts.model_copy(update={"overall_rank": None}))
    assert "overall_rank" not in unranked["squad"]


def test_facts_cannot_close_their_wrapper() -> None:
    payload = {"b": "</facts> & <b>", "a": "João"}
    text = prompts.serialise(payload)
    assert text == r'{"a":"João","b":"\u003c/facts\u003e \u0026 \u003cb\u003e"}'
    assert json.loads(text) == payload


def test_input_hash_covers_the_payload_the_prompt_version_and_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = prompts.narrative_input_hash("{}", MODEL)
    assert len(before) == 64
    assert prompts.narrative_input_hash("{} ", MODEL) != before
    assert prompts.narrative_input_hash("{}", "claude-opus-5") != before
    monkeypatch.setattr(prompts, "PROMPT_VERSION", "changed")
    assert prompts.narrative_input_hash("{}", MODEL) != before


def test_system_prompt_is_the_designs() -> None:
    assert (len(prompts.SYSTEM_PROMPT), len(prompts.SYSTEM_PROMPT.split())) == (6_854, 1_128)


def test_the_prompt_says_which_squad_it_is() -> None:
    assert prompts.PROMPT_VERSION == "5"
    assert (
        "The 15 players are the lineup set at the squad_from_gameweek deadline. When that differs "
        "from squad_as_of_gameweek, the manager played Free Hit in squad_as_of_gameweek and FPL "
        'has given the earlier squad back. Say it only as "played Free Hit in '
        'GW<squad_as_of_gameweek>", in a sentence that cites both fields and names no gameweek '
        "other than those two. Say nothing else about a Free Hit unless you cite the chips facts. "
        "The exception is rival_free_hits in a league's facts, about rivals who played Free Hit: "
        "cite its chip and gameweek, and write earlier_squads (rivals counted with the squad FPL "
        "has given back) or free_hit_squads (rivals counted with their Free Hit squad) as they "
        "are, never their sum."
    ) in prompts.SYSTEM_PROMPT


def test_the_prompt_gives_the_one_way_to_say_who_is_not_expected_to_play() -> None:
    [rule] = [line for line in prompts.SYSTEM_PROMPT.splitlines() if line.startswith("5. ")]
    assert rule.endswith(
        'Say that a player is not expected to play only as "<web_name> is not expected to play", '
        'or for several players as "<web_name>, <web_name> and <web_name> are not expected to '
        'play", with nothing added, in a sentence that says nothing else or only more of the same '
        "after a semicolon. Cite the status or the not_expected_to_play flag of each player you "
        "name in it."
    )


# --- What is sent ---


async def test_the_request(app: App) -> None:
    await app.generate(message(GOOD))
    [request], [body] = app.claude.requests, app.claude.bodies()
    assert request.url == "https://api.anthropic.com/v1/messages?beta=true"
    assert request.headers["x-api-key"] == KEY
    assert request.headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert request.extensions["timeout"]["read"] == 120
    [user] = body.pop("messages")
    assert body == {
        "model": MODEL,
        "max_tokens": 16_000,
        "system": [
            {
                "type": "text",
                "text": prompts.SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "output_config": {
            "effort": "medium",
            "format": {"type": "json_schema", "schema": prompts.REPORT_SUMMARY_SCHEMA},
        },
        "fallbacks": "default",
    }
    assert user["role"] == "user"
    task, _, rest = user["content"].partition("\n<facts>\n")
    assert task.startswith("Task: write the squad report summary for GW13.\nReturn a ReportSummary")
    sent, _, end = rest.partition("\n</facts>")
    assert end == ""
    payload = report_payload(SquadFacts.model_validate(app.row().facts))
    assert json.loads(sent) == payload
    assert app.row().narrative_input_hash == prompts.narrative_input_hash(sent, MODEL)


async def test_without_fallbacks_the_plain_endpoint_is_called(
    environment: pytest.MonkeyPatch, report: Report, claude: FakeClaude, session: Session
) -> None:
    environment.setenv("DELTAXI_NARRATIVE_FALLBACKS", "false")
    async with started(claude, session) as app:
        row = await app.generate(message(GOOD))
    [request], [body] = claude.requests, claude.bodies()
    assert request.url == "https://api.anthropic.com/v1/messages"
    assert "anthropic-beta" not in request.headers
    assert "fallbacks" not in body
    assert row.summary_status == NarrativeStatus.ok


# --- Outcomes of a generation ---


async def test_valid_output_is_stored_and_served(app: App, report: Report) -> None:
    before = datetime.now(UTC)
    row = await app.generate(message(GOOD))
    assert row.summary == GOOD
    assert row.summary_status == NarrativeStatus.ok
    assert (row.model, row.prompt_version) == (MODEL, prompts.PROMPT_VERSION)
    assert (row.input_tokens, row.output_tokens) == (7_500, 4_000)
    assert row.cost_usd == Decimal(USAGE_COST)
    assert (row.summary_error, row.summary_carried_from) == (None, None)
    assert row.narrative_generated_at is not None
    assert row.narrative_generated_at >= before
    assert (row.generated_at, row.facts_hash) == (report.generated_at, report.facts_hash)

    served = await app.narrative()
    written = row.narrative_generated_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert served == {
        "state": "ok",
        "reason": None,
        "generated_at": written,
        "model": MODEL,
        "carried_from_generated_at": None,
        "poll_after_seconds": None,
        "sentences": GOOD["sentences"],
    }
    assert len(app.claude.requests) == 1  # unchanged facts are not paid for twice


async def test_an_ungrounded_output_is_corrected_once(app: App) -> None:
    row = await app.generate(message(UNGROUNDED), message(GOOD))
    assert (row.summary_status, row.summary) == (NarrativeStatus.ok, GOOD)
    assert (row.input_tokens, row.output_tokens) == (15_000, 8_000)
    assert row.cost_usd == 2 * Decimal(USAGE_COST)

    first, second = app.claude.bodies()
    question, answer, correction = second.pop("messages")
    assert [question] == first.pop("messages")
    assert second == first
    assert answer == {
        "role": "assistant",
        "content": [THINKING, {"type": "text", "text": json.dumps(UNGROUNDED)}],
    }
    assert correction == {
        "role": "user",
        "content": "Your previous output was rejected by the grounding check. Return the full "
        "corrected JSON object. Change only what is needed to fix these problems and add no new "
        f"claims.\n- sentence 4: R6: {VIOLATION}",
    }


async def test_a_second_ungrounded_output_is_discarded(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    stale: Json = copy.deepcopy(UNGROUNDED) | {"gameweek": 12}
    row = await app.generate(message(UNGROUNDED), message(stale))
    assert row.summary_status == NarrativeStatus.rejected_grounding
    assert row.summary is None
    assert row.summary_error == "grounding:R7@output,R6@4"
    assert row.cost_usd == 2 * Decimal(USAGE_COST)
    [rejected] = [r.getMessage() for r in caplog.records if "rejected output" in r.getMessage()]
    assert "Haaland's form is 4.6." in rejected

    # The same input is not tried again.
    assert await app.state() == ("absent", "rejected_grounding")
    assert len(app.claude.requests) == 2


async def test_the_correction_lists_at_most_ten_problems(app: App) -> None:
    bad = {"gameweek": 13, "sentences": [specific("Nobody plays.") for _ in range(9)]}
    await app.generate(message(bad), message(GOOD))
    lines = app.claude.bodies()[1]["messages"][2]["content"].splitlines()[1:]
    assert len(lines) == 10
    assert all(line.startswith("- sentence ") for line in lines)


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        (message(json.dumps(GOOD)[:200], stop_reason="max_tokens"), "max_tokens"),
        (message("not JSON"), "JSON"),
        (message("", content=[THINKING]), "JSON"),
    ],
    ids=["truncated", "not-json", "no-text"],
)
async def test_an_unreadable_output_uses_the_retry(
    app: App, reply: httpx2.Response, problem: str
) -> None:
    row = await app.generate(reply, message(GOOD))
    assert row.summary_status == NarrativeStatus.ok
    line = app.claude.bodies()[1]["messages"][-1]["content"].splitlines()[-1]
    assert line.startswith("- whole output: R1: ")
    assert problem in line


async def test_an_empty_answer_is_not_echoed(app: App) -> None:
    """The API refuses a message without content."""
    await app.generate(message("", content=[]), message(GOOD))
    assert [m["role"] for m in app.claude.bodies()[1]["messages"]] == ["user", "user"]


@pytest.mark.parametrize(
    ("category", "error"), [("cyber", "refusal:cyber"), (None, "refusal:none")]
)
async def test_a_refusal_is_final(app: App, category: str | None, error: str) -> None:
    row = await app.generate(refusal(category))
    assert row.summary_status == NarrativeStatus.unavailable_refused
    assert (row.summary, row.summary_error) == (None, error)
    assert (row.input_tokens, row.output_tokens) == (7_500, 0)
    assert await app.state() == ("absent", "refused")
    assert len(app.claude.requests) == 1


async def test_a_refusal_of_the_correction_counts_both_calls(app: App) -> None:
    row = await app.generate(message(UNGROUNDED), refusal())
    assert row.summary_status == NarrativeStatus.unavailable_refused
    assert (row.input_tokens, row.output_tokens) == (15_000, 4_000)


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (failure(400), "BadRequestError:400"),
        (failure(401), "AuthenticationError:401"),
        (failure(403), "PermissionDeniedError:403"),
        (failure(404), "NotFoundError:404"),
        (failure(429), "RateLimitError:429"),
        (failure(500), "InternalServerError:500"),
        (httpx2.ConnectError("refused"), "APIConnectionError"),
        (httpx2.ReadTimeout("slow"), "APITimeoutError"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
async def test_an_api_error_waits_before_another_try(
    environment: pytest.MonkeyPatch,
    report: Report,
    claude: FakeClaude,
    session: Session,
    reply: httpx2.Response | Exception,
    error: str,
) -> None:
    environment.setenv("DELTAXI_NARRATIVE_MAX_RETRIES", "0")
    async with started(claude, session) as app:
        row = await app.generate(reply)
        assert row.summary_status == NarrativeStatus.unavailable_api_error
        assert (row.summary, row.summary_error) == (None, error)
        assert await app.state() == ("absent", "api_error")
        assert len(claude.requests) == 1

        app.edit(narrative_generated_at=datetime.now(UTC) - timedelta(minutes=11))
        assert (await app.generate(message(GOOD))).summary_status == NarrativeStatus.ok


async def test_the_sdk_retries_what_can_be_retried(app: App) -> None:
    row = await app.generate(failure(529), failure(429), message(GOOD))
    assert row.summary_status == NarrativeStatus.ok
    assert row.input_tokens == 7_500  # failed calls report no usage


async def test_an_error_on_the_correction_keeps_the_first_calls_cost(app: App) -> None:
    row = await app.generate(message(UNGROUNDED), failure(400))
    assert row.summary_status == NarrativeStatus.unavailable_api_error
    assert row.cost_usd == Decimal(USAGE_COST)


async def test_a_rejected_request_logs_why(app: App, caplog: pytest.LogCaptureFixture) -> None:
    """The sign that fallbacks and a schema cannot be combined after all."""
    await app.generate(failure(400, "fallbacks: not with output_config.format"))
    assert "fallbacks: not with output_config.format" in caplog.text


# --- The request path, check by check ---


async def test_a_request_never_waits_for_the_model(app: App) -> None:
    app.claude.hold.clear()
    app.claude.replies = [message(GOOD)]
    assert await app.state() == ("generating", None)
    assert await app.state() == ("generating", None)
    row = app.row()
    assert row.summary_status == NarrativeStatus.generating
    assert row.narrative_input_hash is not None
    assert await app.narrative("?narrative=false") == {
        **dict.fromkeys(["generated_at", "model", "carried_from_generated_at"]),
        **{"state": "absent", "reason": "not_requested"},
        **{"poll_after_seconds": None, "sentences": None},
    }
    app.claude.hold.set()
    await app.settle()
    assert await app.state() == ("ok", None)
    assert len(app.claude.requests) == 1


async def test_concurrent_requests_start_one_generation(app: App) -> None:
    app.claude.replies = [message(GOOD)]
    states = await asyncio.gather(*(app.state() for _ in range(5)))
    await app.settle()
    assert ("generating", None) in states
    assert {state for state, _ in states} <= {"generating", "ok"}
    assert len(app.claude.requests) == 1


async def test_a_generation_of_a_dead_process_is_restarted(app: App) -> None:
    now = datetime.now(UTC)
    generating = NarrativeStatus.generating
    app.edit(summary_status=generating, narrative_generated_at=now - timedelta(minutes=14))
    assert await app.state() == ("generating", None)
    await app.settle()
    assert app.claude.requests == []

    app.edit(narrative_generated_at=now - timedelta(minutes=16))
    assert (await app.generate(message(GOOD))).summary_status == NarrativeStatus.ok


async def test_facts_that_change_during_a_generation(app: App, writer: AsyncSession) -> None:
    """The text of one row never reaches another, and only one generation runs at a time."""
    seen: list[tuple[str, str]] = []

    async def poll() -> Json:
        response = await app.client.get("/api/v1/report")
        body: Json = response.json()
        state, sentences = body["narrative"]["state"], body["narrative"]["sentences"]
        assert response.headers.get("Retry-After") == ("5" if state == "generating" else None)
        if sentences is not None:
            seen.append((body["facts_hash"], sentences[0]["text"]))
        return body

    app.claude.hold.clear()
    app.claude.replies = [message(GOOD)]
    assert (await poll())["narrative"]["state"] == "generating"
    await app.claude.asked.wait()
    first = app.row()
    await change_facts(app, writer, 411, form=Decimal("9.9"), ep_next=Decimal("9.9"))
    second = app.row()
    assert second.id != first.id
    untouched = second.model_dump()

    for _ in range(2):
        body = await poll()
        assert (body["facts_hash"], body["narrative"]["state"]) == (
            second.facts_hash,
            "generating",
        )
    assert len(app.narrator.tasks) == 1
    assert len(app.claude.requests) == 1
    assert app.row().model_dump() == untouched

    app.claude.hold.set()
    await app.settle()
    first, second = stored_reports(app.session)
    assert (first.summary_status, first.summary) == (NarrativeStatus.ok, GOOD)
    assert first.cost_usd == Decimal(USAGE_COST)
    assert second.model_dump() == untouched
    assert (second.summary, second.cost_usd) == (None, None)

    fresh: Json = copy.deepcopy(GOOD)
    fresh["sentences"][0]["text"] = fresh["sentences"][0]["text"].replace("3.8", "9.9")
    app.claude.replies = [message(fresh)]
    assert (await poll())["narrative"]["state"] == "generating"
    await app.settle()
    assert (await poll())["narrative"]["state"] == "ok"
    assert len(app.claude.requests) == 2
    first, second = stored_reports(app.session)
    assert (first.summary, second.summary) == (GOOD, fresh)
    assert second.summary_carried_from is None
    assert seen == [(second.facts_hash, fresh["sentences"][0]["text"])]


async def test_a_dead_generation_for_earlier_facts_does_not_block(
    app: App, writer: AsyncSession
) -> None:
    started_at = datetime.now(UTC) - timedelta(minutes=16)
    app.edit(summary_status=NarrativeStatus.generating, narrative_generated_at=started_at)
    await change_facts(app, writer, 1, form=Decimal("9.9"))
    assert (await app.generate(message(GOOD))).summary_status == NarrativeStatus.ok


async def test_requests_for_two_rows_of_a_gameweek_start_one_generation(
    app: App, writer: AsyncSession, database_url: str
) -> None:
    """One request read its row just before a refresh stored the next."""
    await change_facts(app, writer, 1, form=Decimal("9.9"))
    app.claude.replies = [message(GOOD)]
    engine = create_engine(database_url)

    async def ask(row: Report) -> str:
        async with open_session(engine) as session:
            report = await session.get_one(Report, row.id)
            block = await narrative_block(
                session, report, SquadFacts.model_validate(report.facts), app.narrator, request=True
            )
            return block.state

    rows = stored_reports(app.session)
    # Both requests pass the check made without a lock, then wait here.
    app.session.exec(select(Report).order_by(col(Report.id)).with_for_update()).all()
    async with asyncio.TaskGroup() as requests:
        asked = [requests.create_task(ask(row)) for row in rows]
        await asyncio.sleep(0.3)
        assert not any(request.done() for request in asked)
        app.session.commit()
    await app.settle()
    await engine.dispose()
    assert len(app.claude.requests) == 1
    assert "generating" in {request.result() for request in asked}


async def test_a_generation_that_was_replaced_only_records_its_cost(app: App) -> None:
    app.claude.hold.clear()
    app.claude.replies = [message(GOOD)]
    await app.state()
    await app.claude.asked.wait()
    replaced_at = datetime.now(UTC)
    app.edit(narrative_generated_at=replaced_at)  # as another process would on taking over
    app.claude.hold.set()
    await app.settle()
    row = app.row()
    assert (row.summary_status, row.summary) == (NarrativeStatus.generating, None)
    assert row.narrative_generated_at == replaced_at
    assert row.cost_usd == Decimal(USAGE_COST)


async def test_without_a_key_nothing_stored_is_lost(
    environment: pytest.MonkeyPatch, app: App
) -> None:
    await app.generate(message(GOOD))
    environment.delenv("ANTHROPIC_API_KEY")
    async with started(app.claude, app.session) as keyless:
        assert await keyless.state() == ("ok", None)

        now = datetime.now(UTC)
        keyless.edit(summary_status=NarrativeStatus.generating, narrative_generated_at=now)
        assert await keyless.state() == ("generating", None)
        assert keyless.row().summary_status == NarrativeStatus.generating

        # A summary for another input is not shown, and not thrown away either.
        keyless.edit(summary_status=NarrativeStatus.ok, narrative_input_hash="another input")
        assert await keyless.state() == ("absent", "no_key")
        assert keyless.row().summary_status == NarrativeStatus.ok


async def test_a_key_that_is_added_later_is_used(
    environment: pytest.MonkeyPatch, report: Report, claude: FakeClaude, session: Session
) -> None:
    environment.delenv("ANTHROPIC_API_KEY")
    async with started(claude, session) as app:
        assert await app.state() == ("absent", "no_key")
        assert app.row().summary_status == NarrativeStatus.unavailable_no_key
    environment.setenv("ANTHROPIC_API_KEY", KEY)
    async with started(claude, session) as app:
        assert (await app.generate(message(GOOD))).summary_status == NarrativeStatus.ok


@pytest.mark.parametrize("status", ["unavailable_refused", "rejected_grounding"])
async def test_a_final_outcome_holds_for_its_input_only(app: App, status: str) -> None:
    await app.generate(message(GOOD))
    app.edit(summary_status=NarrativeStatus(status), summary=None)
    assert (await app.state())[0] == "absent"
    app.edit(narrative_input_hash="another input")
    row = await app.generate(message(GOOD))
    assert row.summary_status == NarrativeStatus.ok
    assert row.cost_usd == 2 * Decimal(USAGE_COST)  # the row keeps what its earlier try cost


def add_strategy_cost(session: Session, cost: str, gameweek: int = GW) -> None:
    session.add(
        StrategyResult(
            manager_id=ME,
            gameweek=gameweek,
            strategy_id="template",
            facts={},
            verdict={},
            facts_hash=cost,
            explanation_status=NarrativeStatus.ok,
            cost_usd=Decimal(cost),
            generated_at=datetime.now(UTC),
        )
    )
    session.commit()


async def test_the_ceiling_counts_reports_and_strategies_of_the_gameweek(
    environment: pytest.MonkeyPatch, app: App
) -> None:
    app.edit(cost_usd=Decimal("2.0000"))
    add_strategy_cost(app.session, "3.0000")
    assert await app.state() == ("absent", "ceiling_reached")
    assert app.row().summary_status == NarrativeStatus.unavailable_budget
    assert app.claude.requests == []

    environment.setenv("DELTAXI_NARRATIVE_BUDGET_USD_PER_GW", "5.01")
    async with started(app.claude, app.session) as raised:
        assert (await raised.generate(message(GOOD))).summary_status == NarrativeStatus.ok


async def test_another_gameweeks_cost_does_not_count(app: App) -> None:
    add_strategy_cost(app.session, "9.0000", gameweek=G)
    add_strategy_cost(app.session, "4.9999")
    assert (await app.generate(message(GOOD))).summary_status == NarrativeStatus.ok


async def test_a_still_valid_summary_is_carried_to_new_facts(
    app: App, writer: AsyncSession
) -> None:
    source = await app.generate(message(GOOD))
    await change_facts(app, writer, 1, form=Decimal("9.9"))  # Raya, whom no sentence mentions
    carried = await app.narrative()
    row = app.row()
    assert row.id != source.id
    assert (carried["state"], carried["sentences"]) == ("carried", GOOD["sentences"])
    assert carried["model"] == MODEL
    first = await app.narrative("?narrative=false")
    assert first == carried
    source = app.session.get_one(Report, source.id)
    assert source.narrative_generated_at is not None
    written = source.narrative_generated_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert carried["carried_from_generated_at"] == written
    assert row.summary_carried_from == source.id
    assert (row.input_tokens, row.output_tokens, row.cost_usd) == (0, 0, 0)

    # A second carry points at the text's origin, not at the copy.
    await change_facts(app, writer, 1, form=Decimal("9.8"))
    assert (await app.narrative())["state"] == "carried"
    assert app.row().summary_carried_from == source.id
    assert len(app.claude.requests) == 1


async def test_a_summary_the_new_facts_contradict_is_not_carried(
    app: App, writer: AsyncSession
) -> None:
    await app.generate(message(GOOD))
    await change_facts(app, writer, 411, form=Decimal("9.9"), ep_next=Decimal("9.9"))
    fresh: Json = copy.deepcopy(GOOD)
    fresh["sentences"][0]["text"] = fresh["sentences"][0]["text"].replace("3.8", "9.9")
    row = await app.generate(message(fresh))
    assert (row.summary, row.summary_carried_from) == (fresh, None)


async def test_an_older_summary_is_tried_when_the_newest_does_not_hold(
    app: App, writer: AsyncSession
) -> None:
    source = await app.generate(message(GOOD))
    before = app.session.get_one(PlayerGameweekSnapshot, (411, GW))
    form, ep_next = before.form, before.ep_next
    await change_facts(app, writer, 411, form=Decimal("9.9"), ep_next=Decimal("9.9"))
    fresh: Json = copy.deepcopy(GOOD)
    fresh["sentences"][0]["text"] = fresh["sentences"][0]["text"].replace("3.8", "9.9")
    newest = await app.generate(message(fresh))
    # His numbers go back, and in the same refresh Raya's form makes these facts new.
    app.session.get_one(PlayerGameweekSnapshot, (1, GW)).form = Decimal("9.9")
    await change_facts(app, writer, 411, form=form, ep_next=ep_next)
    carried = await app.narrative()
    row = app.row()
    assert row.id not in (source.id, newest.id)
    assert (carried["state"], carried["sentences"]) == ("carried", GOOD["sentences"])
    assert row.summary_carried_from == source.id
    assert len(app.claude.requests) == 2


NEWS_50 = "Ankle injury - 50% chance of playing"
PEDRO_RUN = specific("João Pedro faces a tough run.", "/squad/flags/8")
WITH_PEDRO_RUN: Json = copy.deepcopy(GOOD)
WITH_PEDRO_RUN["sentences"][2] = PEDRO_RUN


@pytest.mark.parametrize(
    ("summary", "element_id", "columns", "still_validates"),
    [
        (GOOD, 504, {"chance_of_playing_next_round": 50, "news": NEWS_50}, True),
        (GOOD, 411, {"form": Decimal("9.9")}, True),
        (
            WITH_PEDRO_RUN,
            165,
            {"status": PlayerStatus.a, "chance_of_playing_next_round": None, "news": ""},
            False,
        ),
    ],
    ids=["another-player-still-has-75", "another-fact-still-has-3.8", "pointer-is-gone"],
)
async def test_a_summary_citing_a_changed_fact_is_not_carried(
    app: App,
    writer: AsyncSession,
    summary: Json,
    element_id: int,
    columns: Json,
    still_validates: bool,
) -> None:
    source = await app.generate(message(summary))
    assert source.summary == summary
    await change_facts(app, writer, element_id, **columns)
    payload = report_payload(SquadFacts.model_validate(app.row().facts))
    violations = validate(summary, payload, await read_catalogue(writer), "report")
    assert (violations == []) is still_validates  # so validating alone is not enough

    row = await app.generate(refusal())
    assert row.id != source.id
    assert (row.summary, row.summary_carried_from) == (None, None)


async def test_a_change_no_sentence_cites_does_not_stop_a_carry_over(
    app: App, writer: AsyncSession
) -> None:
    await app.generate(message(GOOD))
    await change_facts(app, writer, 411, selected_by_percent=Decimal("9.9"))  # cited for his form
    assert await app.state() == ("carried", None)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ({"x": 1}, {"x": 1, "uncited": 2}, True),
        ({"x": 1}, {"x": 2}, False),
        ({"x": 1}, {"x": "1"}, False),
        ({"x": 1}, {"x": True}, False),
        ({"x": 1}, {"x": 1.0}, False),
        ({"x": 1}, {}, False),
        ({}, {"x": 1}, False),
        ({"x": {"a": 1, "b": [2]}}, {"x": {"b": [2], "a": 1}}, True),
        ({"x": {"a": 1, "b": [2]}}, {"x": {"a": 1, "b": [2, 3]}}, False),
        ({"x": [1, 2]}, {"x": [2, 1]}, False),
    ],
)
def test_cited_facts_must_be_equal_in_type_and_value(old: Json, new: Json, expected: bool) -> None:
    summary = {"sentences": [general("Nothing cited."), specific("Cited.", "/x")]}
    assert cites_unchanged_facts(summary, old, new) is expected


async def test_a_summary_of_an_earlier_prompt_is_not_carried(
    environment: pytest.MonkeyPatch, app: App, writer: AsyncSession
) -> None:
    await app.generate(message(GOOD))
    await change_facts(app, writer, 1, form=Decimal("9.9"))
    environment.setattr(prompts, "PROMPT_VERSION", "changed")
    assert (await app.generate(message(GOOD))).summary_carried_from is None


async def test_facts_of_an_earlier_shape_are_not_carried_from(
    app: App, writer: AsyncSession
) -> None:
    """A row an earlier version of the app stored must not break the request."""
    source = await app.generate(message(GOOD))
    app.edit(facts={**source.facts, "dropped_since": 1})
    await change_facts(app, writer, 1, form=Decimal("9.9"))
    assert (await app.generate(message(GOOD))).summary_carried_from is None


async def test_a_summary_of_another_gameweek_is_never_used(app: App) -> None:
    row = app.row()
    columns = row.model_dump(exclude={"id", "gameweek", "facts_hash", "summary", "summary_status"})
    earlier = Report(
        **columns,
        gameweek=G,
        facts_hash="gameweek 12",
        summary=GOOD,
        summary_status=NarrativeStatus.ok,
    )
    app.session.add(earlier)
    app.session.commit()
    app.claude.replies = [message(GOOD)]
    assert await app.state() == ("generating", None)
    await app.settle()


@pytest.mark.parametrize("change", ["prompt", "model"])
async def test_a_new_prompt_or_model_is_a_new_input(
    environment: pytest.MonkeyPatch, app: App, change: str
) -> None:
    before = await app.generate(message(GOOD))
    if change == "prompt":
        environment.setattr(prompts, "PROMPT_VERSION", "changed")
    else:
        environment.setenv("DELTAXI_NARRATIVE_MODEL", "claude-opus-5")
    old_hash = before.narrative_input_hash
    async with started(app.claude, app.session) as changed:
        not_shown = await changed.narrative("?narrative=false")
        assert not_shown["reason"] == "not_requested"
        row = await changed.generate(message(GOOD))
    assert row.narrative_input_hash != old_hash
    assert row.prompt_version == prompts.PROMPT_VERSION


async def test_narrative_false_serves_a_stored_summary_and_starts_nothing(app: App) -> None:
    assert (await app.narrative("?narrative=false"))["reason"] == "not_requested"
    assert app.row().summary_status == NarrativeStatus.not_requested
    await app.generate(message(GOOD))
    assert (await app.narrative("?narrative=false"))["state"] == "ok"


async def test_generations_wait_for_a_free_slot(app: App) -> None:
    async with app.narrator.slots, app.narrator.slots:  # the default allows two
        app.claude.replies = [message(GOOD)]
        assert await app.state() == ("generating", None)
        await asyncio.sleep(0.2)
        assert app.claude.requests == []
    await app.settle()
    assert await app.state() == ("ok", None)


async def test_stopping_the_app_stops_a_generation(
    report: Report, claude: FakeClaude, session: Session
) -> None:
    claude.hold.clear()
    claude.replies = [message(GOOD)]
    async with asyncio.timeout(10):
        async with started(claude, session) as app:
            await app.state()
        assert app.narrator.tasks == set()
    assert app.row().summary_status == NarrativeStatus.generating  # restarted after 15 minutes


# --- Cost ---


def logged(caplog: pytest.LogCaptureFixture) -> Json:
    """The fields of the one line a generation logs."""
    prefix = "event=narrative_generation "
    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith(prefix)]
    return json.loads(line.removeprefix(prefix))


async def test_the_log_line(app: App, caplog: pytest.LogCaptureFixture) -> None:
    row = await app.generate(message(UNGROUNDED), message(GOOD))
    line = logged(caplog)
    usage = line.pop("usage")
    assert [entry["output_tokens"] for entry in usage] == [4_000, 4_000]
    assert line == {
        "kind": "report",
        "strategy_id": None,
        "manager_id": ME,
        "gameweek": GW,
        "narrative_input_hash": row.narrative_input_hash,
        "prompt_version": prompts.PROMPT_VERSION,
        "status": "ok",
        "error": None,
        "attempts": 2,
        "model": MODEL,
        "input_tokens": 15_000,
        "output_tokens": 8_000,
        "thinking_tokens": 6_600,
        "cache_creation_input_tokens": 3_000,
        "cache_read_input_tokens": 0,
        "cost_usd": "0.2230",
        "cost_estimate_usd": None,
        "cost_flag": None,
        "request_ids": ["req_fake", "req_fake"],
        "stop_reason": "end_turn",
        "recommended_model": None,
    }
    # Neither the key, nor what was sent, nor what the model wrote.
    assert KEY not in caplog.text
    assert "Haaland" not in caplog.text
    assert app.claude.bodies()[0]["messages"][0]["content"] not in caplog.text
    assert not [s for s in GOOD["sentences"] if s["text"] in caplog.text]


def test_info_lines_of_the_app_are_written_under_uvicorn() -> None:
    """Uvicorn configures only its own loggers. A process of its own, as pytest adds handlers."""
    script = """
import logging, uvicorn
uvicorn.Config("app.main:app").load()
from app.main import create_app
create_app()
logging.getLogger("app.narrative.client").info("one line")
logging.getLogger("some.library").info("not ours")
"""
    ran = subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=True,
    )
    [line] = ran.stderr.splitlines()
    assert line.endswith("INFO app.narrative.client: one line")


FALLBACK = {
    "type": "fallback",
    "from": {"model": MODEL},
    "to": {"model": "claude-opus-4-8"},
    "trigger": {"type": "refusal", "category": "bio"},
}


def served_by_fallback(output: Json, model: str, *, iterations: bool = True) -> httpx2.Response:
    tokens = {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 1_000}
    answer = {"input_tokens": 6_000, "output_tokens": 800, **tokens}
    declined = {"input_tokens": 7_000, "output_tokens": 0, **tokens}
    entries = [
        {"type": "message", "model": MODEL, **declined},
        {"type": "fallback_message", "model": model, **answer},
    ]
    return message(
        output,
        model=model,
        content=[FALLBACK, {"type": "text", "text": json.dumps(output)}],
        usage={**answer, "iterations": entries} if iterations else answer,
    )


async def test_every_model_of_a_fallback_is_priced(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    bad, good = (served_by_fallback(o, "claude-opus-4-8") for o in (UNGROUNDED, GOOD))
    row = await app.generate(bad, good)
    assert row.model == "claude-opus-4-8"
    assert (row.input_tokens, row.output_tokens) == (2 * 15_000, 2 * 800)
    # 7000 x 4 + 1000 x 0.20, then 6000 x 5 + 800 x 25 + 1000 x 0.50, per million; twice
    assert row.cost_usd == 2 * Decimal("0.0787")
    assert logged(caplog)["cost_flag"] is None
    # The switch is echoed where it appeared.
    assert app.claude.bodies()[1]["messages"][1]["content"][0] == FALLBACK


async def test_a_fallback_without_per_attempt_usage_is_flagged(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    row = await app.generate(served_by_fallback(GOOD, "claude-opus-4-8", iterations=False))
    assert row.cost_usd == Decimal("0.0505")
    assert logged(caplog)["cost_flag"] == "top_level_only"


async def test_an_unknown_model_is_costed_at_the_highest_prices(
    environment: pytest.MonkeyPatch,
    report: Report,
    claude: FakeClaude,
    session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    prices = {
        MODEL: {"input": 4, "output": 20, "cache_read": 0.2, "cache_write": 5},
        "claude-dear-input": {"input": 10, "output": 1, "cache_read": 2, "cache_write": 1},
    }
    environment.setenv("DELTAXI_NARRATIVE_PRICES", json.dumps(prices))
    usage = {**USAGE, "cache_read_input_tokens": 1_000}
    async with started(claude, session) as app:
        row = await app.generate(message(GOOD, model="claude-unlisted", usage=usage))
    # (6000 x 10 + 4000 x 20 + 1500 x 5 + 1000 x 2) / 1,000,000 dollars
    assert row.cost_usd == Decimal("0.1495")
    line = logged(caplog)
    assert (line["cost_usd"], line["cost_flag"]) == (None, "unknown_model")
    assert line["cost_estimate_usd"] == "0.1495"
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "claude-unlisted" in warning.getMessage()


async def test_a_refusal_logs_the_recommended_model(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    await app.generate(refusal("bio", recommended_model="claude-opus-4-8"))
    line = logged(caplog)
    assert (line["status"], line["error"]) == ("unavailable_refused", "refusal:bio")
    assert line["recommended_model"] == "claude-opus-4-8"


# --- Settings ---


def test_the_model_needs_a_price(environment: pytest.MonkeyPatch) -> None:
    """Without one the spend ceiling could not be kept."""
    environment.setenv("DELTAXI_NARRATIVE_MODEL", "claude-unlisted")
    with pytest.raises(ValueError, match="narrative_prices"):
        Settings()
    prices = {"claude-unlisted": {"input": 1, "output": 2, "cache_read": 0, "cache_write": 1}}
    environment.setenv("DELTAXI_NARRATIVE_PRICES", json.dumps(prices))
    assert Settings().narrative_prices["claude-unlisted"].output == 2
