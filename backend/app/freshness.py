"""Whether data is current: the ingestion runs behind it and the FPL client's own state."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol

from fastapi import Depends, Request
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import IngestionRun, RunKind, RunStatus
from app.schemas import PartialInfo, StaleInfo, Status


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
    last_complete: IngestionRun | None


async def read_run_history(session: AsyncSession, kind: RunKind) -> RunHistory:
    newest_first = (
        select(IngestionRun)
        .where(IngestionRun.kind == kind)
        .order_by(col(IngestionRun.started_at).desc())
        .limit(1)
    )
    complete = newest_first.where(IngestionRun.status == RunStatus.complete)
    return RunHistory(
        newest=(await session.exec(newest_first)).first(),
        last_complete=(await session.exec(complete)).first(),
    )


def compute_stale(
    histories: Collection[RunHistory], *, upstream_down: bool, now: datetime
) -> StaleInfo | None:
    """Stale when FPL cannot be reached: the data is as old as its oldest last complete run."""
    if not upstream_down:
        return None
    finished = [run.finished_at for h in histories if (run := h.last_complete) and run.finished_at]
    since = min(finished, default=now).replace(microsecond=0)
    failed = [run for h in histories if (run := h.newest) and run.status == RunStatus.failed]
    latest_failure = max(failed, key=lambda run: run.started_at, default=None)
    return StaleInfo(
        reason="upstream_down",
        since=since,
        age_seconds=int((now - since).total_seconds()),
        last_error=latest_failure.error if latest_failure else None,
    )


def status_of(stale: StaleInfo | None, partial: PartialInfo | None) -> Status:
    """The worst of the applicable values: stale, then partial, then complete."""
    if stale is not None:
        return "stale"
    return "complete" if partial is None else "partial"
