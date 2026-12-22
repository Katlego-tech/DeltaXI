"""The entry run whose squad and leagues are served, and whether they are still current."""

from dataclasses import dataclass
from datetime import datetime

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.report import no_squad_yet
from app.freshness import compute_stale, read_entry_history, read_run_history
from app.gameweeks import current_gameweek
from app.models import Manager, RunKind
from app.schemas import StaleInfo


@dataclass(frozen=True)
class SquadRun:
    me: Manager
    current: int  # the gameweek whose deadline passed last
    gameweek: int  # the gameweek of the squad: an earlier one until the new squad is ingested
    finished_at: datetime
    stale: StaleInfo | None


async def read_squad_run(session: AsyncSession, now: datetime, *, upstream_down: bool) -> SquadRun:
    """The newest complete entry run. Raises the `no_squad_yet` error when there is none."""
    current = await current_gameweek(session, now)
    me = (await session.exec(select(Manager).where(Manager.is_me))).first()
    entry = await read_entry_history(session, me.id if me else None)
    run = entry.last_complete
    if current == 0 or me is None or run is None or run.gameweek is None or run.finished_at is None:
        raise await no_squad_yet(session, entry, current, now)
    reference = (await read_run_history(session, RunKind.reference)).last_complete
    stale = compute_stale(
        [await read_entry_history(session, me.id, run.gameweek)],
        upstream_down=upstream_down,
        now=now,
        check_refresh=True,
        awaited_since=run.finished_at if current > run.gameweek else None,
        bootstrap_fetched_at=reference.finished_at if reference else None,
    )
    return SquadRun(
        me=me, current=current, gameweek=run.gameweek, finished_at=run.finished_at, stale=stale
    )
