"""Whether data is current: the ingestion runs behind it and the FPL client's own state."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol

from fastapi import Depends, Request
from sqlalchemy import ColumnElement
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.metrics import LeagueMetrics
from app.models import IngestionRun, RunKind, RunStatus
from app.schemas import PartialInfo, PartialLeague, StaleInfo, StaleReason, Status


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
    return await _read_history(session, [RunStatus.complete], col(IngestionRun.kind) == kind)


async def read_league_history(session: AsyncSession, league_id: int, gameweek: int) -> RunHistory:
    return await _read_history(
        session,
        [RunStatus.complete, RunStatus.partial],
        col(IngestionRun.kind) == RunKind.league,
        col(IngestionRun.target_id) == league_id,
        col(IngestionRun.gameweek) == gameweek,
    )


def compute_stale(
    histories: Collection[RunHistory],
    *,
    upstream_down: bool,
    now: datetime,
    check_refresh: bool = False,
) -> StaleInfo | None:
    """Stale when FPL cannot be reached or, with `check_refresh`, when the last refresh failed.

    The data is as old as its oldest last complete run.
    """
    reason: StaleReason
    if upstream_down:
        reason = "upstream_down"
    elif check_refresh and any(history.refresh_failed for history in histories):
        reason = "refresh_failed"
    else:
        return None
    finished = [run.finished_at for h in histories if (run := h.last_complete) and run.finished_at]
    since = min(finished, default=now).replace(microsecond=0)
    failed = [run for h in histories if (run := h.newest) and run.status == RunStatus.failed]
    latest_failure = max(failed, key=lambda run: run.started_at, default=None)
    return StaleInfo(
        reason=reason,
        since=since,
        age_seconds=int((now - since).total_seconds()),
        last_error=latest_failure.error if latest_failure else None,
    )


def partial_info(metrics: Iterable[LeagueMetrics]) -> PartialInfo | None:
    """Every partial league behind a payload, or None when all of them are complete."""
    leagues = [
        PartialLeague(
            league_id=league.league_id,
            n_entries=league.n_entries,
            expected_entries=league.expected_entries,
            missing_entry_ids=league.missing_entry_ids,
            missing_count=len(league.missing_entry_ids),
        )
        for league in metrics
        if league.status == "partial"
    ]
    return PartialInfo(leagues=leagues) if leagues else None


def status_of(stale: StaleInfo | None, partial: PartialInfo | None) -> Status:
    """The worst of the applicable values: stale, then partial, then complete."""
    if stale is not None:
        return "stale"
    return "complete" if partial is None else "partial"
