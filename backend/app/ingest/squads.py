"""One entry's squad for one gameweek: what my own refresh and a league run store alike."""

from collections.abc import Sequence

from sqlmodel import col, delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import upsert
from app.fpl_client import EntryGameweek, EntryPicksResponse, Pick
from app.ingest.runs import RunFailed
from app.models import ChipName, GameweekPick, ManagerGameweek, Player, Position


async def read_positions(session: AsyncSession, picks: EntryPicksResponse) -> dict[int, Position]:
    """The playing position of every pick. A new signing may not be a stored player yet."""
    elements = {pick.element for pick in picks.picks}
    found = await session.exec(
        select(Player.id, Player.position).where(col(Player.id).in_(elements))
    )
    positions = {element: Position(position) for element, position in found}
    if missing := sorted(elements - positions.keys()):
        raise RunFailed(f"players {missing} are not stored: run refresh-reference first")
    return positions


async def store_picks(
    session: AsyncSession, entry_id: int, gameweek: int, picks: Sequence[Pick]
) -> None:
    """Make the stored picks of this gameweek exactly these."""
    elements = [pick.element for pick in picks]
    await session.exec(
        delete(GameweekPick).where(
            col(GameweekPick.manager_id) == entry_id,
            col(GameweekPick.gameweek) == gameweek,
            col(GameweekPick.element_id).not_in(elements),
        )
    )
    rows = [
        GameweekPick(
            manager_id=entry_id,
            gameweek=gameweek,
            element_id=pick.element,
            position=pick.position,
            multiplier=pick.multiplier,
            is_captain=pick.is_captain,
            is_vice_captain=pick.is_vice_captain,
        )
        for pick in picks
    ]
    await upsert(session, rows)


def gameweek_row(entry_id: int, row: EntryGameweek, chip: str | None) -> ManagerGameweek:
    """Raises `ValueError` for a chip that the model has no name for."""
    return ManagerGameweek(
        manager_id=entry_id,
        gameweek=row.event,
        points=row.points,
        total_points=row.total_points,
        rank=row.rank,
        overall_rank=row.overall_rank,
        bank=row.bank,
        value=row.value,
        event_transfers=row.event_transfers,
        event_transfers_cost=row.event_transfers_cost,
        points_on_bench=row.points_on_bench,
        active_chip=None if chip is None else ChipName(chip),
    )
