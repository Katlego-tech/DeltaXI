"""Whether data is current: the ingestion runs behind it and the FPL client's own state."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Protocol

from fastapi import Depends, Request
from sqlalchemy import ColumnElement
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.metrics import LeagueMetrics
from app.models import IngestionRun, LeagueEntry, RunKind, RunStatus
from app.schemas import PartialInfo, PartialLeague, StaleInfo, StaleReason, Status

# Twice the 12 h reference cadence: the scheduler has stopped without recording a failure.
REFRESH_OVERDUE_AFTER = timedelta(hours=24)


# A partial league run stored the standings and some picks, so its league can be analysed.
INGESTED = [RunStatus.complete, RunStatus.partial]


class UpstreamState(Protocol):
    """The part of the FPL client the API reads."""

    @property
    def upstream_down(self) -> bool: ...


def read_upstream_down(request: Request) -> bool:
    """True when the last FPL request failed. Without a client nothing has failed, so False."""
    client: UpstreamState | None = request.app.state.fpl_client
    return client is not None and client.upstream_down


UpstreamDownDep = Annotated[bool, Depends(read_upstream_down)]


@dataclass(frozen=True)
class RunHistory:
    newest: IngestionRun | None  # any outcome
    last_complete: IngestionRun | None  # for one league, a partial run counts: it stored data

    @property
    def refresh_failed(self) -> bool:
        """The newest run failed, after an earlier one had stored good data."""
        newest, good = self.newest, self.last_complete
        return (
            newest is not None
            and newest.status == RunStatus.failed
            and newest.finished_at is not None
            and good is not None
            and good.finished_at is not None
            and newest.finished_at > good.finished_at
        )


async def _read_history(
    session: AsyncSession, good: Collection[RunStatus], *conditions: ColumnElement[bool]
) -> RunHistory:
    newest_first = (
        select(IngestionRun)
        .where(*conditions)
        .order_by(col(IngestionRun.started_at).desc())
        .limit(1)
    )
    last_good = newest_first.where(col(IngestionRun.status).in_(good))
    return RunHistory(
        newest=(await session.exec(newest_first)).first(),
        last_complete=(await session.exec(last_good)).first(),
    )


async def read_run_history(session: AsyncSession, kind: RunKind) -> RunHistory:
    conditions = [col(IngestionRun.kind) == kind]
    if kind == RunKind.league:
        # One without a target fetched squads that Free Hits gave back to rivals, and no league.
        conditions.append(col(IngestionRun.target_id).is_not(None))
    return await _read_history(session, [RunStatus.complete], *conditions)


async def read_entry_history(
    session: AsyncSession, manager_id: int | None, gameweek: int | None = None
) -> RunHistory:
    """Runs that fetched a squad: of one manager and for one gameweek, where they are given."""
    conditions = [col(IngestionRun.kind) == RunKind.entry]
    if manager_id is not None:
        conditions.append(col(IngestionRun.target_id) == manager_id)
    if gameweek is not None:
        conditions.append(col(IngestionRun.gameweek) == gameweek)
    return await _read_history(session, [RunStatus.complete], *conditions)


async def read_league_history(session: AsyncSession, league_id: int, gameweek: int) -> RunHistory:
    return await _read_history(
        session,
        INGESTED,
        col(IngestionRun.kind) == RunKind.league,
        col(IngestionRun.target_id) == league_id,
        col(IngestionRun.gameweek) == gameweek,
    )


async def read_ingested_gameweeks(session: AsyncSession, *, up_to: int) -> dict[int | None, int]:
    """For each league, the newest gameweek until `up_to` with a complete or partial run and
    stored standings. The run of a league that had grown past the cap ends without them.
    """
    standings = select(LeagueEntry.manager_id).where(
        LeagueEntry.league_id == IngestionRun.target_id,
        LeagueEntry.gameweek == IngestionRun.gameweek,
    )
    newest = await session.exec(
        select(IngestionRun.target_id, func.max(IngestionRun.gameweek))
        .where(
            IngestionRun.kind == RunKind.league,
            col(IngestionRun.gameweek) <= up_to,
            col(IngestionRun.status).in_(INGESTED),
            standings.exists(),
        )
        .group_by(col(IngestionRun.target_id))
    )
    return {league_id: gameweek for league_id, gameweek in newest if gameweek is not None}


def compute_stale(
    histories: Collection[RunHistory],
    *,
    upstream_down: bool,
    now: datetime,
    check_refresh: bool = False,
    awaited_since: datetime | None = None,
    bootstrap_fetched_at: datetime | None = None,
) -> StaleInfo | None:
    """Why the payload is only the last good data, or None. The first reason that applies wins.

    FPL cannot be reached; with `check_refresh`, the last refresh failed; `awaited_since` is when
    the last squad was fetched, given when a deadline has passed since; `bootstrap_fetched_at` is
    more than a day ago. The data is as old as its oldest last complete run.
    """
    reason: StaleReason
    if upstream_down:
        reason = "upstream_down"
    elif check_refresh and any(history.refresh_failed for history in histories):
        reason = "refresh_failed"
    elif awaited_since is not None:
        reason = "awaiting_ingest"
    elif bootstrap_fetched_at is not None and now - bootstrap_fetched_at > REFRESH_OVERDUE_AFTER:
        reason = "refresh_overdue"
    else:
        return None
    finished = [run.finished_at for h in histories if (run := h.last_complete) and run.finished_at]
    oldest = min(finished, default=now)
    since = awaited_since if awaited_since and reason == "awaiting_ingest" else oldest
    since = since.replace(microsecond=0)
    failed = [run for h in histories if (run := h.newest) and run.status == RunStatus.failed]
    latest_failure = max(failed, key=lambda run: run.started_at, default=None)
    failure_matters = reason in ("upstream_down", "refresh_failed")
    return StaleInfo(
        reason=reason,
        since=since,
        age_seconds=int((now - since).total_seconds()),
        last_error=latest_failure.error if latest_failure and failure_matters else None,
    )


def partial_league(metrics: LeagueMetrics) -> PartialLeague:
    return PartialLeague(
        league_id=metrics.league_id,
        n_entries=metrics.n_entries,
        expected_entries=metrics.expected_entries,
        missing_entry_ids=metrics.missing_entry_ids,
        missing_count=len(metrics.missing_entry_ids),
    )


def partial_info(metrics: Iterable[LeagueMetrics]) -> PartialInfo | None:
    """Every partial league behind a payload, or None when all of them are complete."""
    leagues = [partial_league(league) for league in metrics if league.status == "partial"]
    return PartialInfo(leagues=leagues) if leagues else None


def status_of(stale: StaleInfo | None, partial: PartialInfo | None) -> Status:
    """The worst of the applicable values: stale, then partial, then complete."""
    if stale is not None:
        return "stale"
    return "complete" if partial is None else "partial"
