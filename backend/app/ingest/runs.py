"""The life of an `IngestionRun`. No other module may change a run's `status`."""

import asyncio
from collections.abc import Awaitable, Callable, Collection, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.fpl_client import FplClient, FplError
from app.ingest import RunInProgress
from app.models import IngestionRun, RunKind, RunStatus

ACTIVE = (RunStatus.pending, RunStatus.running)
TRANSITIONS = {
    RunStatus.pending: {RunStatus.running, RunStatus.failed},
    RunStatus.running: {RunStatus.complete, RunStatus.partial, RunStatus.failed},
}
INTERRUPTED = "interrupted"
CREATE_RUN_LOCK = 1  # the key of a PostgreSQL advisory lock; nothing else uses one


class IllegalTransition(Exception):
    """A change of status that the design does not draw."""


class RunFailed(Exception):
    """A required step of a run did not succeed. The message becomes the run's error."""


@contextmanager
def known_values() -> Iterator[None]:
    """Fails the run when FPL sends a position, status or chip that the model has no name for."""
    try:
        yield
    except ValueError as error:
        raise RunFailed(f"FPL sent a value DeltaXI does not know: {error}") from error


def utc_now() -> datetime:
    return datetime.now(UTC)


async def create_run(
    session: AsyncSession,
    kind: RunKind,
    *,
    target_id: int | None,
    gameweek: int | None,
    now: datetime,
    created: set[UUID] | None = None,
) -> IngestionRun:
    """Commit a pending run. Raises `RunInProgress` while another one for the same work is active.

    The lock makes the check and the insert one step, whichever process asks. The id is added to
    `created`, also when it stays unknown whether the commit arrived.
    """
    await session.exec(select(func.pg_advisory_xact_lock(CREATE_RUN_LOCK)))
    found = await session.exec(
        select(IngestionRun).where(
            IngestionRun.kind == kind,
            col(IngestionRun.target_id).is_not_distinct_from(target_id),
            col(IngestionRun.gameweek).is_not_distinct_from(gameweek),
            col(IngestionRun.status).in_(ACTIVE),
        )
    )
    if (active := found.first()) is not None:
        since = active.started_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        message = f"{kind} run {active.id} is already {active.status} since {since}"
        await session.rollback()
        raise RunInProgress(message)
    run = IngestionRun(
        kind=kind,
        target_id=target_id,
        gameweek=gameweek,
        status=RunStatus.pending,
        started_at=now,
    )
    if created is not None:
        created.add(run.id)
    session.add(run)
    await session.commit()
    return run


async def move_run(
    session: AsyncSession,
    run: IngestionRun,
    status: RunStatus,
    *,
    now: datetime,
    error: str | None = None,
) -> None:
    """Change the status, judged by the row as it is in the database. The caller commits."""
    stored = select(IngestionRun.status).where(IngestionRun.id == run.id).with_for_update()
    current = RunStatus((await session.exec(stored)).one())
    if status not in TRANSITIONS.get(current, ()) or (
        status == RunStatus.partial and run.kind != RunKind.league
    ):
        raise IllegalTransition(f"{run.kind} run {run.id}: {current} to {status}")
    run.status = status
    run.error = error
    if status == RunStatus.running:
        run.started_at = now
    else:
        run.finished_at = now


async def execute_run(
    session: AsyncSession,
    client: FplClient,
    run: IngestionRun,
    work: Callable[[], Awaitable[RunStatus | None]],
    *,
    now: Callable[[], datetime],
) -> IngestionRun:
    """Do `work` as `run`, and end the run as `work` says, or as complete, or as failed.

    What `work` has not committed itself is one commit with the end of the run, so a failure leaves
    none of it. An `FplError` or `RunFailed` is an outcome and is recorded;
    anything else is recorded and raised.
    """
    sent_before = client.requests_sent
    try:
        await move_run(session, run, RunStatus.running, now=now())
        await session.commit()
        outcome = await work() or RunStatus.complete
        run.request_count = client.requests_sent - sent_before
        await move_run(session, run, outcome, now=now())
        await session.commit()
    except BaseException as error:
        await session.rollback()
        await session.refresh(run)
        if run.status in ACTIVE:  # otherwise something else has ended it
            run.request_count = client.requests_sent - sent_before
            await move_run(session, run, RunStatus.failed, now=now(), error=_error_text(error))
            await session.commit()
        if not isinstance(error, FplError | RunFailed):
            raise
    return run


async def fail_interrupted_runs(
    session: AsyncSession, *, now: datetime, only: Collection[UUID] | None = None
) -> None:
    """End, and commit, the runs that nobody will end any more, so that new ones can start.

    Those are all the open ones when a process has just started, and later `only` its own.
    """
    left = select(IngestionRun).where(col(IngestionRun.status).in_(ACTIVE))
    error = "interrupted by restart"
    if only is not None:
        left = left.where(col(IngestionRun.id).in_(only))
        error = INTERRUPTED
    for run in (await session.exec(left)).all():
        await move_run(session, run, RunStatus.failed, now=now, error=error)
    await session.commit()


def _error_text(error: BaseException) -> str:
    if isinstance(error, FplError | RunFailed):
        return str(error)
    if isinstance(error, asyncio.CancelledError | KeyboardInterrupt | SystemExit):
        return INTERRUPTED
    # The text of an unexpected error can quote stored rows, so only its kind is kept.
    return f"unexpected {type(error).__name__}"
