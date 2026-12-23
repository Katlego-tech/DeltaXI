"""GET /report: the stored facts and flags about my squad for the next gameweek."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, FastAPI, Query, Request, Response
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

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
from app.ingest import UNKNOWN_ENTRY_ERROR
from app.ingest.entry import read_missing_squad
from app.models import Manager, RunKind, RunStatus
from app.narrative.client import Narrator
from app.narrative.report_summary import narrative_block, stored_facts
from app.report.facts import (
    LAST_GAMEWEEK,
    IncompleteData,
    ReportCounts,
    SquadFacts,
    report_counts,
)
from app.schemas import Envelope, ReportNarrative, UtcDateTime
from app.snapshots import read_report


@asynccontextmanager
async def _narration(app: FastAPI) -> AsyncIterator[None]:
    """Runs inside the app's own start-up and shutdown, so its engine outlives the narrator."""
    async with Narrator(app.state.settings, app.state.engine) as narrator:
        app.state.narrator = narrator
        yield


router = APIRouter(lifespan=_narration)

RETRY_AFTER_SECONDS = 10


class ReportResponse(Envelope):
    generated_at: UtcDateTime
    squad_as_of_gameweek: int
    squad_from_gameweek: int
    facts_hash: str
    facts: SquadFacts
    counts: ReportCounts
    narrative: ReportNarrative


@router.get("/report")
async def get_report(
    request: Request,
    response: Response,
    upstream_down: UpstreamDownDep,
    gw: Annotated[int | None, Query(ge=1, le=LAST_GAMEWEEK)] = None,
    narrative: Literal["true", "false"] = "true",
) -> ReportResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    async with open_session(request.app.state.engine) as session:
        squad = await read_last_squad(session, now, past_the_season=gw is not None)
        gameweek = gw or squad.next_gameweek
        row = await read_report(session, squad.manager_id, gameweek)
        facts = stored_facts(row, past=gameweek < squad.next_gameweek) if row else None
        if row is None or facts is None:
            if gameweek != squad.next_gameweek:
                message = f"no report is stored for gameweek {gameweek}"
                raise ApiError("no_report", 404, message, {"gameweek": gameweek})
            raise await squad.not_built(session, f"report for gameweek {gameweek}")

        stale = compute_stale(
            [
                squad.reference,
                await read_entry_history(session, squad.manager_id, row.squad_as_of_gameweek),
            ],
            upstream_down=upstream_down,
            now=now,
            check_refresh=True,
            awaited_since=squad.awaited_since,
            bootstrap_fetched_at=facts.source.bootstrap_fetched_at,
        )
        block = await narrative_block(
            session, row, facts, request.app.state.narrator, request=narrative == "true"
        )
        if block.poll_after_seconds is not None:
            response.headers["Retry-After"] = str(block.poll_after_seconds)
        return ReportResponse(
            gameweek=row.gameweek,
            generated_at=row.generated_at,
            status=status_of(stale, None),
            partial=None,  # facts are whole, or there is no row
            stale=stale,
            squad_as_of_gameweek=row.squad_as_of_gameweek,
            squad_from_gameweek=facts.squad_from_gameweek,
            facts_hash=row.facts_hash,
            facts=facts,
            counts=report_counts(facts),
            narrative=block,
        )


@dataclass(frozen=True)
class LastSquad:
    """My squad as of the last deadline it was ingested for, which advice starts from."""

    manager_id: int
    gameweek: int
    awaited_since: datetime | None  # set when a deadline has passed since
    entry: RunHistory
    reference: RunHistory

    @property
    def next_gameweek(self) -> int:
        return self.gameweek + 1

    async def not_built(self, session: AsyncSession, what: str) -> ApiError:
        """Why the facts step has not stored `what`."""
        for run in (self.reference.newest, self.entry.newest):
            missing = IncompleteData.missing_in(run.error) if run and run.error else None
            if missing is not None:
                message = f"the {what} cannot be built: {missing} is missing"
                return ApiError("data_incomplete", 503, message, {"missing": missing})
        squad_from = await read_missing_squad(session, self.manager_id, self.gameweek)
        if squad_from is not None:
            return await self._not_restored(session, what, squad_from)
        return not_ready(what, f"the {what} has not been built yet")

    async def _not_restored(self, session: AsyncSession, what: str, squad_from: int) -> ApiError:
        """Nothing is built before the squad that a Free Hit gave back is stored."""
        details: dict[str, Any] = {
            "reason": "squad_not_restored",
            "squad_from_gameweek": squad_from,
        }
        # A run for a later gameweek does not ask for this squad, so its failure says nothing here.
        run = (await read_entry_history(session, self.manager_id, self.gameweek)).newest
        if run is not None and run.status == RunStatus.failed:
            details["last_error"] = run.error
            why = f"the last attempt to fetch it failed ({run.error})"
        else:
            why = "it has not been fetched yet"
        message = (
            f"the {what} waits for your GW{squad_from} squad, which FPL has given back to you "
            f"after your Free Hit: {why}"
        )
        return not_ready(what, message, **details)


def not_ready(what: str, message: str, **details: Any) -> ApiError:
    retry = {"Retry-After": str(RETRY_AFTER_SECONDS)}
    return ApiError("data_not_ready", 503, message, {"what": what, **details}, headers=retry)


async def read_last_squad(
    session: AsyncSession, now: datetime, *, past_the_season: bool = False
) -> LastSquad:
    """Raises the `ApiError` for having no squad or, unless `past_the_season`, no next gameweek."""
    current = await current_gameweek(session, now)
    me = (await session.exec(select(Manager.id).where(Manager.is_me))).first()
    entry = await read_entry_history(session, me)
    run = entry.last_complete
    if current == 0 or me is None or run is None or run.gameweek is None:
        raise await no_squad_yet(session, entry, current, now)
    if current == LAST_GAMEWEEK and not past_the_season:
        message = "the last gameweek has begun, so there is no next one to report on"
        raise ApiError("season_complete", 404, message, {"gameweek": LAST_GAMEWEEK})
    return LastSquad(
        manager_id=me,
        # After a deadline the last squad is served until the new one is ingested.
        gameweek=run.gameweek,
        awaited_since=run.finished_at if current > run.gameweek else None,
        entry=entry,
        reference=await read_run_history(session, RunKind.reference),
    )


async def no_squad_yet(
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
