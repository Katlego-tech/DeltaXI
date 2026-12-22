"""The manager's own squad, history, chips, transfers and leagues, as of the current gameweek."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from sqlmodel import col, func, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import upsert
from app.fpl_client import (
    EntryHistoryResponse,
    EntryPicksResponse,
    EntryResponse,
    FplClient,
    FplNotFound,
    Pick,
    TransferRecord,
)
from app.gameweeks import read_squad_from_gameweek, squad_from_gameweek
from app.ingest import UNKNOWN_ENTRY_ERROR, GameweekNotLive
from app.ingest.leagues import discover_leagues
from app.ingest.lineup import SLOTS, deadline_lineup
from app.ingest.reference import current_event
from app.ingest.runs import RunFailed, create_run, execute_run, known_values, utc_now
from app.ingest.squads import gameweek_row, read_positions, store_picks
from app.models import (
    ChipName,
    ChipPlay,
    GameweekPick,
    IngestionRun,
    Manager,
    ManagerGameweek,
    ManagerTransfer,
    MiniLeague,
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
    discovered: list[MiniLeague] | None = None,
    created: set[UUID] | None = None,
) -> IngestionRun:
    """Store the squad `entry_id` had at the last deadline, or nothing at all.

    After a Free Hit the squad that FPL has given back is stored as well. When that is all that
    is missing, it is all that is asked for and written: see `restore_squad_before`.

    The leagues the entry is in now are added to `discovered`; they are stored if the run completes.
    The id of the run is added to `created`.

    `session` comes from `open_session` and has nothing pending. Raises `GameweekNotLive` before
    the season's first deadline, and `RunInProgress`.
    """
    bootstrap = await client.get_bootstrap()
    gameweek = current_event(bootstrap.events, now())
    if gameweek is None:
        raise GameweekNotLive(None)
    missing = await read_missing_squad(session, entry_id, gameweek)
    if missing is not None:
        return await restore_squad_before(
            session, client, entry_id, gameweek, missing, now=now, created=created
        )
    has_squad = await _has_squad(session, entry_id, gameweek)
    run = await create_run(
        session,
        RunKind.entry,
        target_id=entry_id,
        gameweek=gameweek,
        now=now(),
        created=created,
    )

    async def work() -> None:
        try:
            entry = await client.get_entry(entry_id)
        except FplNotFound as error:
            raise RunFailed(f"{UNKNOWN_ENTRY_ERROR} {entry_id}") from error
        history = await client.get_entry_history(entry_id)
        with known_values():
            chips = _chip_rows(entry_id, history)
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
            lineup = deadline_lineup(picks, await read_positions(session, picks))
        earlier = squad_from_gameweek(chips, entry.started_event, gameweek)
        earlier_lineup: list[Pick] = []
        if earlier not in (None, gameweek) and not await _has_picks(session, entry_id, earlier):
            earlier_lineup = await _squad_before(session, client, entry_id, earlier, gameweek)

        await _store_manager(session, entry, now())
        with known_values():
            gameweeks = _gameweek_rows(entry_id, history, picks)
        await upsert(session, gameweeks)
        await upsert(session, chips)
        if lineup:
            await store_picks(session, entry_id, gameweek, lineup)
        if earlier is not None and earlier_lineup:
            await store_picks(session, entry_id, earlier, earlier_lineup)
        await upsert(session, [_transfer_row(transfer) for transfer in transfers])
        leagues = await discover_leagues(
            session, client, entry_id, entry, size_cap=size_cap, now=now()
        )
        if discovered is not None:
            discovered.extend(leagues)

    return await execute_run(session, client, run, work, now=now)


async def read_missing_squad(session: AsyncSession, entry_id: int, gameweek: int) -> int | None:
    """The gameweek whose squad FPL gave back after a Free Hit in `gameweek`, if only that lacks.

    None when that squad is stored or there is none, and before a complete run for `gameweek`,
    which fetches it itself.
    """
    if not await _has_squad(session, entry_id, gameweek):
        return None
    earlier = await read_squad_from_gameweek(session, entry_id, gameweek)
    if earlier in (None, gameweek) or await _has_picks(session, entry_id, earlier):
        return None
    return earlier


async def restore_squad_before(
    session: AsyncSession,
    client: FplClient,
    entry_id: int,
    gameweek: int,
    missing: int,
    *,
    now: Callable[[], datetime] = utc_now,
    created: set[UUID] | None = None,
) -> IngestionRun:
    """One more entry run for `gameweek` that adds the squad of `missing` and changes no other row.

    Raises `RunInProgress`.
    """
    run = await create_run(
        session,
        RunKind.entry,
        target_id=entry_id,
        gameweek=gameweek,
        now=now(),
        created=created,
    )

    async def work() -> None:
        lineup = await _squad_before(session, client, entry_id, missing, gameweek)
        await store_picks(session, entry_id, missing, lineup)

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


async def _has_picks(session: AsyncSession, entry_id: int, gameweek: int) -> bool:
    """Whether the whole squad of this gameweek is stored."""
    picks = select(func.count()).where(
        GameweekPick.manager_id == entry_id, GameweekPick.gameweek == gameweek
    )
    return (await session.exec(picks)).one() == len(SLOTS)


async def _squad_before(
    session: AsyncSession, client: FplClient, entry_id: int, gameweek: int, free_hit: int
) -> list[Pick]:
    """The deadline lineup of `gameweek`, which FPL gave back after the Free Hit."""
    try:
        picks = await client.get_entry_picks(entry_id, gameweek)
        return deadline_lineup(picks, await read_positions(session, picks))
    except (FplNotFound, RunFailed) as error:
        reason = "FPL has no picks for it" if isinstance(error, FplNotFound) else str(error)
        raise RunFailed(
            f"the squad before the Free Hit of gameweek {free_hit}, gameweek {gameweek}, "
            f"could not be read: {reason}"
        ) from error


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


def _gameweek_rows(
    entry_id: int, history: EntryHistoryResponse, picks: EntryPicksResponse | None
) -> list[ManagerGameweek]:
    """Every gameweek of the history. The picks response replaces the row of its own gameweek."""
    chips = {chip.event: chip.name for chip in history.chips}
    rows = {row.event: (row, chips.get(row.event)) for row in history.current}
    if picks is not None:
        rows[picks.entry_history.event] = (picks.entry_history, picks.active_chip)
    return [gameweek_row(entry_id, row, chip) for row, chip in rows.values()]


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
