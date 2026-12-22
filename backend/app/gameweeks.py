"""Which gameweek it is, from the stored deadlines, and which one my squad is from.

The one place the API computes G, and the only one that computes S.
"""

from collections.abc import Iterable
from datetime import datetime

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import ChipName, ChipPlay, Gameweek, Manager


async def current_gameweek(session: AsyncSession, now: datetime) -> int:
    """G: the highest gameweek whose deadline is at or before `now`; 0 before the first one."""
    passed = select(Gameweek.id).where(Gameweek.deadline_time <= now)
    return (await session.exec(passed.order_by(col(Gameweek.id).desc()).limit(1))).first() or 0


async def next_deadline(session: AsyncSession, now: datetime) -> datetime | None:
    """The first deadline after `now`, or None when the last one has passed."""
    ahead = select(Gameweek.deadline_time).where(Gameweek.deadline_time > now)
    return (await session.exec(ahead.order_by(col(Gameweek.deadline_time)).limit(1))).first()


def squad_from_gameweek(chip_plays: Iterable[ChipPlay], started_event: int, g: int) -> int | None:
    """S: the gameweek whose deadline lineup a manager holds after the deadline of `g`.

    FPL gives the earlier squad back after a Free Hit, so S is the last gameweek without one.
    None when there is no such gameweek since the manager's first, `started_event`.
    """
    free_hits = {play.gameweek for play in chip_plays if play.name == ChipName.freehit}
    held = (gameweek for gameweek in range(g, started_event - 1, -1) if gameweek not in free_hits)
    return next(held, None)


async def read_squad_from_gameweek(session: AsyncSession, manager_id: int, g: int) -> int | None:
    """S from the stored chips. None also when the manager's first gameweek is not stored."""
    manager = await session.get(Manager, manager_id)
    if manager is None or manager.started_event is None:
        return None
    chip_plays = await session.exec(select(ChipPlay).where(ChipPlay.manager_id == manager_id))
    return squad_from_gameweek(chip_plays, manager.started_event, g)
