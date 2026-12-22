"""The manager's own squad, history, chips, transfers and leagues, as of the current gameweek."""

from collections.abc import Callable
from datetime import datetime

from sqlmodel import col, delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import upsert
from app.fpl_client import (
    EntryGameweek,
    EntryHistoryResponse,
    EntryPicksResponse,
    EntryResponse,
    FplClient,
    FplNotFound,
    Pick,
    TransferRecord,
)
from app.ingest import UNKNOWN_ENTRY_ERROR, GameweekNotLive
from app.ingest.leagues import store_leagues
from app.ingest.lineup import deadline_lineup
from app.ingest.reference import current_event
from app.ingest.runs import RunFailed, create_run, execute_run, known_values, utc_now
from app.models import (
    ChipName,
    ChipPlay,
    GameweekPick,
    IngestionRun,
    Manager,
    ManagerGameweek,
    ManagerTransfer,
    Player,
    Position,
    RunKind,
    RunStatus,
)


async def refresh_entry(
    session: AsyncSession,
    client: FplClient,
    entry_id: int,
    *,
    size_cap: int,
    now: Callable[[], datetime] = utc_now,
) -> IngestionRun:
    """Store the squad `entry_id` had at the last deadline, or nothing at all.

    `session` comes from `open_session` and has nothing pending. Raises `GameweekNotLive` before
    the season's first deadline, and `RunInProgress`.
    """
    bootstrap = await client.get_bootstrap()
    gameweek = current_event(bootstrap.events, now())
    if gameweek is None:
        raise GameweekNotLive(None)
    has_squad = await _has_squad(session, entry_id, gameweek)
    run = await create_run(session, RunKind.entry, target_id=entry_id, gameweek=gameweek, now=now())

    async def work() -> None:
        try:
            entry = await client.get_entry(entry_id)
        except FplNotFound as error:
            raise RunFailed(f"{UNKNOWN_ENTRY_ERROR} {entry_id}") from error
        history = await client.get_entry_history(entry_id)
        picks: EntryPicksResponse | None = None
        lineup: list[Pick] = []
        transfers: list[TransferRecord] = []
        if not has_squad:
            try:
                picks = await client.get_entry_picks(entry_id, gameweek)
            except FplNotFound as error:
                reason = f"picks for gameweek {gameweek} are not yet available from FPL"
                raise RunFailed(reason) from error
            transfers = await client.get_entry_transfers(entry_id)
            lineup = deadline_lineup(picks, await _positions(session, picks))

        await _store_manager(session, entry, now())
        with known_values():
            gameweeks = _gameweek_rows(entry_id, history, picks)
            chips = _chip_rows(entry_id, history)
        await upsert(session, gameweeks)
        await upsert(session, chips)
        if lineup:
            await _store_picks(session, entry_id, gameweek, lineup)
        await upsert(session, [_transfer_row(transfer) for transfer in transfers])
        await store_leagues(session, entry, size_cap=size_cap, now=now())

    return await execute_run(session, client, run, work, now=now)


async def _has_squad(session: AsyncSession, entry_id: int, gameweek: int) -> bool:
    """Whether a complete entry run stored the picks and transfers of this gameweek.

    Picks alone do not prove it: a league run stores a rival's picks without his transfers.
    """
    complete_run = select(IngestionRun.id).where(
        IngestionRun.kind == RunKind.entry,
        IngestionRun.target_id == entry_id,
        IngestionRun.gameweek == gameweek,
        IngestionRun.status == RunStatus.complete,
    )
    pick = select(GameweekPick.element_id).where(
        GameweekPick.manager_id == entry_id,
        GameweekPick.gameweek == gameweek,
        complete_run.exists(),
    )
    return (await session.exec(pick.limit(1))).first() is not None


async def _positions(session: AsyncSession, picks: EntryPicksResponse) -> dict[int, Position]:
    """The playing position of every pick. A new signing may not be a stored player yet."""
    elements = {pick.element for pick in picks.picks}
    found = await session.exec(
        select(Player.id, Player.position).where(col(Player.id).in_(elements))
    )
    positions = {element: Position(position) for element, position in found}
    if missing := sorted(elements - positions.keys()):
        raise RunFailed(f"players {missing} are not stored: run refresh-reference first")
    return positions


async def _store_manager(session: AsyncSession, entry: EntryResponse, now: datetime) -> None:
    # Only one manager can be me, so a changed entry id takes the mark from the one before.
    others = update(Manager).where(col(Manager.is_me), col(Manager.id) != entry.id)
    await session.exec(others.values(is_me=False))
    manager = Manager(
        id=entry.id,
        entry_name=entry.name,
        player_name=f"{entry.player_first_name} {entry.player_last_name}",
        is_me=True,
        started_event=entry.started_event,
        updated_at=now,
    )
    await upsert(session, [manager])


async def _store_picks(
    session: AsyncSession, entry_id: int, gameweek: int, picks: list[Pick]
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


def _gameweek_rows(
    entry_id: int, history: EntryHistoryResponse, picks: EntryPicksResponse | None
) -> list[ManagerGameweek]:
    """Every gameweek of the history. The picks response replaces the row of its own gameweek."""
    chips = {chip.event: chip.name for chip in history.chips}
    rows = {row.event: (row, chips.get(row.event)) for row in history.current}
    if picks is not None:
        rows[picks.entry_history.event] = (picks.entry_history, picks.active_chip)
    return [_gameweek_row(entry_id, row, chip) for row, chip in rows.values()]


def _gameweek_row(entry_id: int, row: EntryGameweek, chip: str | None) -> ManagerGameweek:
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


def _chip_rows(entry_id: int, history: EntryHistoryResponse) -> list[ChipPlay]:
    return [
        ChipPlay(
            manager_id=entry_id,
            name=ChipName(chip.name),
            gameweek=chip.event,
            played_at=chip.time,
        )
        for chip in history.chips
    ]


def _transfer_row(transfer: TransferRecord) -> ManagerTransfer:
    return ManagerTransfer(
        manager_id=transfer.entry,
        time=transfer.time,
        gameweek=transfer.event,
        element_in_id=transfer.element_in,
        element_in_cost=transfer.element_in_cost,
        element_out_id=transfer.element_out,
        element_out_cost=transfer.element_out_cost,
    )
