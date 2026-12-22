"""GET /report: the stored facts and flags about my squad for the next gameweek."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.config import Settings
from app.db import open_session
from app.errors import ApiError
from app.freshness import (
    RunHistory,
    UpstreamDownDep,
    compute_stale,
    read_entry_history,
    read_run_history,
    status_of,
)
from app.gameweeks import current_gameweek, next_deadline
from app.models import IngestionRun, Manager, NarrativeStatus, Report, RunKind
from app.report.facts import (
    LAST_GAMEWEEK,
    IncompleteData,
    ReportCounts,
    SquadFacts,
    report_counts,
)
from app.schemas import Envelope, NarrativeReason, ReportNarrative, UtcDateTime
from app.snapshots import read_report

router = APIRouter()

RETRY_AFTER_SECONDS = 10
UNKNOWN_ENTRY_ERROR = "FPL has no entry"  # how a refresh of an entry that does not exist ends


class ReportResponse(Envelope):
    generated_at: UtcDateTime
    squad_as_of_gameweek: int
    facts_hash: str
    facts: SquadFacts
    counts: ReportCounts
    narrative: ReportNarrative


@router.get("/report")
async def get_report(
    request: Request,
    upstream_down: UpstreamDownDep,
    gw: Annotated[int | None, Query(ge=1, le=LAST_GAMEWEEK)] = None,
    narrative: Literal["true", "false"] = "true",
) -> ReportResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    async with open_session(request.app.state.engine) as session:
        current = await current_gameweek(session, now)
        me = (await session.exec(select(Manager.id).where(Manager.is_me))).first()
        entry = await read_entry_history(session, me)
        squad = entry.last_complete
        if current == 0 or me is None or squad is None or squad.gameweek is None:
            raise await _no_squad_yet(session, entry, current, now)
        if gw is None and current == LAST_GAMEWEEK:
            message = "the last gameweek has begun, so there is no next one to report on"
            raise ApiError("season_complete", 404, message, {"gameweek": LAST_GAMEWEEK})

        # After a deadline the last squad is served until the new one is ingested.
        next_report = squad.gameweek + 1
        gameweek = gw or next_report
        reference = await read_run_history(session, RunKind.reference)
        row = await read_report(session, me, gameweek)
        if row is None:
            raise _no_row(gameweek, next_report, [reference.newest, entry.newest])

        facts = SquadFacts.model_validate(row.facts)
        stale = compute_stale(
            [reference, await read_entry_history(session, me, row.squad_as_of_gameweek)],
            upstream_down=upstream_down,
            now=now,
            check_refresh=True,
            awaited_since=squad.finished_at if current > squad.gameweek else None,
            bootstrap_fetched_at=facts.source.bootstrap_fetched_at,
        )
        return ReportResponse(
            gameweek=row.gameweek,
            generated_at=row.generated_at,
            status=status_of(stale, None),
            partial=None,  # facts are whole, or there is no row
            stale=stale,
            squad_as_of_gameweek=row.squad_as_of_gameweek,
            facts_hash=row.facts_hash,
            facts=facts,
            counts=report_counts(facts),
            narrative=await _narrative_block(
                session, row, requested=narrative == "true", settings=request.app.state.settings
            ),
        )


async def _no_squad_yet(
    session: AsyncSession, entry: RunHistory, current: int, now: datetime
) -> ApiError:
    last_error = entry.newest.error if entry.newest else None
    if current == 0:
        reason, message = "season_not_started", "the season has not started, so there is no squad"
    elif last_error is not None and last_error.startswith(UNKNOWN_ENTRY_ERROR):
        reason, message = "entry_not_found", last_error
    else:
        reason, message = "entry_not_ingested", "your squad has not been fetched from FPL yet"
    details = {
        "reason": reason,
        "last_error": last_error,
        "next_deadline_time": await next_deadline(session, now),
    }
    return ApiError("no_squad_yet", 404, message, details)


def _no_row(gameweek: int, next_report: int, runs: list[IngestionRun | None]) -> ApiError:
    if gameweek != next_report:
        message = f"no report is stored for gameweek {gameweek}"
        return ApiError("no_report", 404, message, {"gameweek": gameweek})
    for run in runs:
        missing = IncompleteData.missing_in(run.error) if run and run.error else None
        if missing is not None:
            message = f"the report for gameweek {gameweek} cannot be built: {missing} is missing"
            return ApiError("data_incomplete", 503, message, {"missing": missing})
    what = f"report for gameweek {gameweek}"
    return ApiError(
        "data_not_ready",
        503,
        f"the {what} has not been built yet",
        {"what": what},
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


async def _narrative_block(
    session: AsyncSession, row: Report, *, requested: bool, settings: Settings
) -> ReportNarrative:
    if not requested:
        return _absent("not_requested")
    if not settings.anthropic_api_key:
        if row.summary_status != NarrativeStatus.unavailable_no_key:
            row.summary_status = NarrativeStatus.unavailable_no_key
            await session.commit()
        return _absent("no_key")
    # T026 replaces this return with checks 4 to 8 of the narrative request path, and adds checks
    # 1 (stored summary) and 2 (generation in flight) above the no-key branch, so that a request
    # made without a key never overwrites a stored or running summary.
    return _absent("not_requested")


def _absent(reason: NarrativeReason) -> ReportNarrative:
    return ReportNarrative(
        state="absent",
        reason=reason,
        generated_at=None,
        model=None,
        carried_from_generated_at=None,
        poll_after_seconds=None,
        sentences=None,
    )
