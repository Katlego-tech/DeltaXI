"""The written summary of a squad report: served when it is stored, generated when it is not.

A request never waits for Claude. It serves the summary stored for exactly these facts, or carries
over an earlier one that still holds, or starts a background generation and says so.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import open_session
from app.models import NarrativeStatus, Player, Report, StrategyResult, Team
from app.narrative import prompts
from app.narrative.client import Narrator
from app.narrative.grounding import (
    Catalogue,
    CataloguePlayer,
    CatalogueTeam,
    GroundingViolation,
    cited_value,
    validate,
)
from app.report.facts import SquadFacts, report_counts
from app.schemas import NarrativeReason, NarrativeSentence, NarrativeState, ReportNarrative

POLL_AFTER_SECONDS = 5
# Longer than two calls with all their retries, so a generation this old died with its process.
GENERATION_DEADLINE = timedelta(minutes=15)

# The same question would very likely end the same way.
_FINAL: dict[NarrativeStatus, NarrativeReason] = {
    NarrativeStatus.unavailable_refused: "refused",
    NarrativeStatus.rejected_grounding: "rejected_grounding",
}


def report_payload(facts: SquadFacts) -> dict[str, Any]:
    """What Claude is told: the squad without identity, fetch times, ids or prices paid."""
    squad = facts.model_dump(
        mode="json",
        exclude={
            "manager_id": True,
            "gameweek": True,
            "squad_as_of_gameweek": True,
            "source": True,
            "holdings": True,
            "players": {
                "__all__": {
                    "news_added": True,
                    "fixtures": {"__all__": {"fixture_id", "kickoff_time", "opponent_team_id"}},
                }
            },
        },
    )
    if squad["overall_rank"] is None:
        del squad["overall_rank"]
    for flag in squad["flags"]:
        flag["fact_refs"] = [f"/squad{pointer}" for pointer in flag["fact_refs"]]
    return {
        "gameweek": facts.gameweek,
        "squad_as_of_gameweek": facts.squad_as_of_gameweek,
        "squad": squad,
        "counts": report_counts(facts).model_dump(mode="json"),
    }


async def read_catalogue(session: AsyncSession) -> Catalogue:
    """Every stored player and team."""
    players = await session.exec(select(Player))
    teams = await session.exec(select(Team))
    return Catalogue(
        players=tuple(
            CataloguePlayer(p.id, p.web_name, p.first_name, p.second_name, p.team_id)
            for p in players
        ),
        teams=tuple(CatalogueTeam(t.id, t.name, t.short_name) for t in teams),
    )


async def spent_usd(session: AsyncSession, manager_id: int, gameweek: int) -> Decimal:
    """What the narratives of this gameweek have cost so far."""
    total = Decimal(0)
    for table in (Report, StrategyResult):
        cost = await session.exec(
            select(func.sum(table.cost_usd)).where(
                table.manager_id == manager_id, table.gameweek == gameweek
            )
        )
        total += cost.one() or 0
    return total


# --- The request path ---


async def narrative_block(
    session: AsyncSession, report: Report, narrator: Narrator, *, request: bool
) -> ReportNarrative:
    """The narrative of `report`, which must be the row whose facts are served.

    With `request` false the row is only read. Otherwise a generation may be started, and never
    waited for. May commit `session`.
    """
    payload = report_payload(SquadFacts.model_validate(report.facts))
    facts_json = prompts.serialise(payload)
    input_hash = prompts.narrative_input_hash(facts_json, narrator.settings.narrative_model)
    if not request:
        return await _stored(session, report, input_hash) or _absent("not_requested")
    if block := await _stored(session, report, input_hash) or await _in_flight(session, report):
        return block
    # Another request may be first, in any process, so once the lock is ours we look again.
    await _lock_gameweek(session, report)
    if block := await _stored(session, report, input_hash) or await _in_flight(session, report):
        return block
    if reason := await _unavailable(session, report, narrator, input_hash):
        return _absent(reason)
    now = datetime.now(UTC)
    if await _carry_over(session, report, payload, input_hash, now):
        await session.commit()
        return await _stored(session, report, input_hash) or _absent("not_requested")

    report.summary_status = NarrativeStatus.generating
    report.narrative_input_hash = input_hash
    report.prompt_version = prompts.PROMPT_VERSION
    report.narrative_generated_at = now
    report.summary = report.summary_carried_from = report.summary_error = report.model = None
    await session.commit()
    narrator.start(_generate(narrator, report.id, payload, facts_json, started_at=now))
    return _generating()


async def _stored(session: AsyncSession, report: Report, input_hash: str) -> ReportNarrative | None:
    """Check 1: the summary written for, or carried over to, exactly this input."""
    if (
        report.summary_status != NarrativeStatus.ok
        or report.narrative_input_hash != input_hash
        or report.summary is None
    ):
        return None
    carried_from = None
    if report.summary_carried_from is not None:
        origin = select(Report.narrative_generated_at).where(
            Report.id == report.summary_carried_from
        )
        carried_from = (await session.exec(origin)).one()
    return ReportNarrative(
        state="ok" if report.summary_carried_from is None else "carried",
        reason=None,
        generated_at=report.narrative_generated_at,
        model=report.model,
        carried_from_generated_at=carried_from,
        poll_after_seconds=None,
        sentences=[NarrativeSentence(**sentence) for sentence in report.summary["sentences"]],
    )


async def _in_flight(session: AsyncSession, report: Report) -> ReportNarrative | None:
    """Check 2: a summary of this gameweek is being written, if only for earlier facts."""
    running = select(Report.id).where(
        Report.manager_id == report.manager_id,
        Report.gameweek == report.gameweek,
        Report.summary_status == NarrativeStatus.generating,
        col(Report.narrative_generated_at) > datetime.now(UTC) - GENERATION_DEADLINE,
    )
    return _generating() if (await session.exec(running)).first() else None


async def _lock_gameweek(session: AsyncSession, report: Report) -> None:
    """Lock every row of the gameweek until the next commit, and read them again.

    Two requests may serve different rows, if a refresh came between them. The rows are locked
    in one order, so that the two cannot block each other.
    """
    rows = (
        select(Report)
        .where(Report.manager_id == report.manager_id, Report.gameweek == report.gameweek)
        .order_by(col(Report.id))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    (await session.exec(rows)).all()


async def _unavailable(
    session: AsyncSession, report: Report, narrator: Narrator, input_hash: str
) -> NarrativeReason | None:
    """Checks 3 to 6: why no generation may start now, recorded on the row where it is new."""
    settings, status = narrator.settings, report.summary_status
    if not settings.anthropic_api_key:
        await _record(session, report, NarrativeStatus.unavailable_no_key)
        return "no_key"
    if status in _FINAL and report.narrative_input_hash == input_hash:
        return _FINAL[status]
    if status == NarrativeStatus.unavailable_api_error and report.narrative_generated_at:
        cooldown = timedelta(seconds=settings.narrative_api_error_cooldown_s)
        if datetime.now(UTC) - report.narrative_generated_at < cooldown:
            return "api_error"
    spent = await spent_usd(session, report.manager_id, report.gameweek)
    if spent >= settings.narrative_budget_usd_per_gw:
        await _record(session, report, NarrativeStatus.unavailable_budget)
        return "ceiling_reached"
    return None


async def _record(session: AsyncSession, report: Report, status: NarrativeStatus) -> None:
    """Write why there is no summary, but never over a stored one, if only for another input."""
    if report.summary_status not in (NarrativeStatus.ok, status):
        report.summary_status = status
        await session.commit()


async def _carry_over(
    session: AsyncSession,
    report: Report,
    payload: dict[str, Any],
    input_hash: str,
    now: datetime,
) -> bool:
    """Check 7: copy the newest summary of this gameweek if it holds for these facts too.

    Validating it again is not enough: a number that changed for one player may still be found at
    another whom the same sentence cites.
    """
    newest_first = (
        select(Report)
        .where(
            Report.manager_id == report.manager_id,
            Report.gameweek == report.gameweek,
            Report.summary_status == NarrativeStatus.ok,
            Report.prompt_version == prompts.PROMPT_VERSION,
            Report.id != report.id,
        )
        .order_by(col(Report.generated_at).desc())
        .limit(1)
    )
    source = (await session.exec(newest_first)).first()
    if source is None or source.summary is None:
        return False
    try:
        old_payload = report_payload(SquadFacts.model_validate(source.facts))
    except ValidationError:  # stored before the facts took their present shape
        return False
    if not cites_unchanged_facts(source.summary, old_payload, payload):
        return False
    if validate(source.summary, payload, await read_catalogue(session), "report"):
        return False
    report.summary = source.summary
    report.summary_status = NarrativeStatus.ok
    report.summary_carried_from = source.summary_carried_from or source.id
    report.summary_error = None
    report.narrative_input_hash = input_hash
    report.prompt_version = source.prompt_version
    report.model = source.model
    report.narrative_generated_at = now
    _add_usage(report)
    return True


def cites_unchanged_facts(
    summary: Mapping[str, Any], old: Mapping[str, Any], new: Mapping[str, Any]
) -> bool:
    """Whether every fact the summary cites is in both payloads, with the same type and value."""
    for sentence in summary["sentences"]:
        for pointer in sentence["fact_refs"]:
            before, after = cited_value(pointer, old), cited_value(pointer, new)
            # Compared as JSON, because in Python 1 == 1.0 == True.
            if before is None or json.dumps(before, sort_keys=True) != json.dumps(
                after, sort_keys=True
            ):
                return False
    return True


def _add_usage(
    report: Report, input_tokens: int = 0, output_tokens: int = 0, cost_usd: Decimal = Decimal(0)
) -> None:
    """A row sums all its generations, so that no spend drops out of the ceiling."""
    report.input_tokens = (report.input_tokens or 0) + input_tokens
    report.output_tokens = (report.output_tokens or 0) + output_tokens
    report.cost_usd = (report.cost_usd or Decimal(0)) + cost_usd


def _generating() -> ReportNarrative:
    return _without_text("generating", None, POLL_AFTER_SECONDS)


def _absent(reason: NarrativeReason) -> ReportNarrative:
    return _without_text("absent", reason, None)


def _without_text(
    state: NarrativeState, reason: NarrativeReason | None, poll_after_seconds: int | None
) -> ReportNarrative:
    return ReportNarrative(
        state=state,
        reason=reason,
        generated_at=None,
        model=None,
        carried_from_generated_at=None,
        poll_after_seconds=poll_after_seconds,
        sentences=None,
    )


# --- The background generation ---


async def _generate(
    narrator: Narrator,
    report_id: UUID,
    payload: dict[str, Any],
    facts_json: str,
    *,
    started_at: datetime,
) -> None:
    """Write the summary of one row. `started_at` is the mark that the row is still ours."""
    async with narrator.slots:
        async with open_session(narrator.engine) as session:
            report = await session.get_one(Report, report_id, with_for_update=True)
            if not _is_ours(report, started_at):
                return
            # The wait for a slot does not count towards the deadline.
            started_at = report.narrative_generated_at = datetime.now(UTC)
            catalogue = await read_catalogue(session)
            await session.commit()

        def check(output: object) -> list[GroundingViolation]:
            return validate(output, payload, catalogue, "report")

        result = await narrator.generate(
            task=prompts.REPORT_SUMMARY_TASK.format(
                gameweek=payload["gameweek"], facts_json=facts_json
            ),
            schema=prompts.REPORT_SUMMARY_SCHEMA,
            check=check,
            context={
                "kind": "report",
                "strategy_id": None,
                "manager_id": report.manager_id,
                "gameweek": report.gameweek,
                "narrative_input_hash": report.narrative_input_hash,
            },
        )
        async with open_session(narrator.engine) as session:
            report = await session.get_one(Report, report_id, with_for_update=True)
            _add_usage(report, result.input_tokens, result.output_tokens, result.cost_usd)
            if _is_ours(report, started_at):
                report.summary = result.output
                report.summary_status = result.status
                report.summary_error = result.error
                report.model = result.model
                report.narrative_generated_at = datetime.now(UTC)
            await session.commit()


def _is_ours(report: Report, started_at: datetime) -> bool:
    return (
        report.summary_status == NarrativeStatus.generating
        and report.narrative_generated_at == started_at
    )
