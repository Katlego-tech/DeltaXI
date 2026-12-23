"""Which gameweek it is, from the stored deadlines, and which one a manager's squad is from.

The one place the API computes G, and the only one that computes S, mine or a rival's.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from datetime import datetime

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import (
    ChipName,
    ChipPlay,
    Gameweek,
    GameweekPick,
    Manager,
    ManagerGameweek,
)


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


def rival_squad_from(chips: Mapping[int, ChipName | None], g: int) -> int | None:
    """The gameweek whose squad a rival holds after the deadline of `g`, from what is stored.

    `chips` maps each gameweek whose picks are stored to the chip played in it. None when that
    squad is not stored, or not known because a gameweek after it is not.
    """
    last = _last_without_free_hit(chips, g)
    return last if last in chips else None


def missing_earlier_squad(chips: Mapping[int, ChipName | None], g: int) -> int | None:
    """The gameweek to ask FPL for, to learn which squad a Free Hit in `g` gave back.

    None when that squad is stored, and without a stored Free Hit in `g`.
    """
    last = _last_without_free_hit(chips, g)
    return None if last == g or last in chips else last


def _last_without_free_hit(chips: Mapping[int, ChipName | None], g: int) -> int | None:
    """The last gameweek until `g` that is not stored as one with a Free Hit."""
    return next((gw for gw in range(g, 0, -1) if chips.get(gw) != ChipName.freehit), None)


async def read_stored_chips(
    session: AsyncSession, manager_ids: Collection[int], g: int
) -> dict[int, dict[int, ChipName | None]]:
    """For each manager, the chip of every gameweek until `g` whose picks are stored."""
    picks = select(GameweekPick.element_id).where(
        GameweekPick.manager_id == ManagerGameweek.manager_id,
        GameweekPick.gameweek == ManagerGameweek.gameweek,
    )
    rows = await session.exec(
        select(
            ManagerGameweek.manager_id, ManagerGameweek.gameweek, ManagerGameweek.active_chip
        ).where(
            col(ManagerGameweek.manager_id).in_(manager_ids),
            ManagerGameweek.gameweek <= g,
            picks.exists(),
        )
    )
    chips: defaultdict[int, dict[int, ChipName | None]] = defaultdict(dict)
    for manager_id, gameweek, chip in rows:
        chips[manager_id][gameweek] = None if chip is None else ChipName(chip)
    return chips
