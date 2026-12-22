"""The manager's classic leagues: which can be analysed, and the squads of everyone in them."""

import logging
from collections.abc import Callable, Iterable
from datetime import datetime

from redis.asyncio import Redis
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import upsert
from app.fpl_client import (
    ClassicLeagueRef,
    EntryPicksResponse,
    EntryResponse,
    FplClient,
    FplError,
    FplNotFound,
    StandingsResult,
)
from app.ingest import GameweekNotLive
from app.ingest.runs import RunFailed, create_run, execute_run, known_values, utc_now
from app.ingest.squads import gameweek_row, read_positions, store_picks
from app.models import (
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    MiniLeague,
    RunKind,
    RunStatus,
)
from app.snapshots import read_my_id, rebuild_league_snapshots

logger = logging.getLogger(__name__)

PUBLIC, PRIVATE = "s", "x"
FAILURES_IN_A_ROW = 3  # then FPL is taken to be down, and the rest is not asked for


# --- Discovery ---


def eligibility_of(league: ClassicLeagueRef, size_cap: int) -> LeagueEligibility:
    """Decided from the entry alone, before any standings request."""
    if league.league_type == PUBLIC:
        return LeagueEligibility.skipped_public
    if league.rank_count > size_cap:
        return LeagueEligibility.skipped_size
    return LeagueEligibility.eligible


def skip_reason_of(league: MiniLeague, size_cap: int) -> str | None:
    match league.eligibility:
        case LeagueEligibility.eligible:
            return None
        case LeagueEligibility.skipped_public:
            return "skipped — public league"
        case LeagueEligibility.skipped_size:
            return f"skipped — {league.size} entries exceeds the cap of {size_cap}"


async def discover_leagues(
    session: AsyncSession,
    client: FplClient,
    entry_id: int,
    entry: EntryResponse | None = None,
    *,
    size_cap: int,
    now: datetime,
) -> list[MiniLeague]:
    """Store every classic league the entry is in now, skipped ones included, and return them.

    Costs one request, or none when the caller already has the `entry`. A league the entry has
    left stays stored and is not returned. The caller commits.
    """
    if entry is None:
        entry = await client.get_entry(entry_id)
    leagues = entry.leagues.classic
    for league_type in sorted({league.league_type for league in leagues} - {PUBLIC, PRIVATE}):
        logger.warning("unknown league_type %r", league_type)
    rows = [
        MiniLeague(
            id=league.id,
            name=league.name,
            league_type=league.league_type,
            size=league.rank_count,
            eligibility=eligibility_of(league, size_cap),
            discovered_at=now,
        )
        for league in leagues
    ]
    await upsert(session, rows, keep={"discovered_at"})
    current = select(MiniLeague).where(col(MiniLeague.id).in_([row.id for row in rows]))
    again = {"populate_existing": True}
    return list(await session.exec(current.order_by(col(MiniLeague.id)), execution_options=again))


# --- Ingestion ---


async def ingest_leagues(
    session: AsyncSession,
    client: FplClient,
    redis: Redis,
    leagues: Iterable[MiniLeague],
    gw: int,
    *,
    size_cap: int,
    force: bool = False,
    now: Callable[[], datetime] = utc_now,
) -> list[IngestionRun]:
    """One pass over the eligible ones of `leagues`, the smallest first."""
    eligible = [
        (league.size, league.id)
        for league in leagues
        if league.eligibility == LeagueEligibility.eligible
    ]
    failed_in_pass: set[int] = set()
    return [
        await ingest_league(
            session,
            client,
            redis,
            league_id,
            gw,
            size_cap=size_cap,
            force=force,
            failed_in_pass=failed_in_pass,
            now=now,
        )
        for _, league_id in sorted(eligible)
    ]


async def ingest_league(
    session: AsyncSession,
    client: FplClient,
    redis: Redis,
    league_id: int,
    gw: int,
    *,
    size_cap: int,
    force: bool = False,
    failed_in_pass: set[int] | None = None,
    now: Callable[[], datetime] = utc_now,
) -> IngestionRun:
    """Store the standings of an eligible league and the picks of everyone in it but me.

    Picks that are already stored are not fetched again. Those of a finished gameweek may contain
    automatic substitutions, so they are only fetched with `force`. The entries in `failed_in_pass`
    are not tried, and those that fail here are added.

    `session` comes from `open_session` and has nothing pending; my own entry is stored. Raises
    `GameweekNotLive`, `RunInProgress`, or `ValueError` for a league that is not eligible.
    """
    league = await session.get(MiniLeague, league_id, populate_existing=True)
    if league is None or league.eligibility != LeagueEligibility.eligible:
        raise ValueError(f"league {league_id} is not a stored, eligible league")
    me = await read_my_id(session)
    events = {event.id: event for event in (await client.get_bootstrap()).events}
    if gw not in events or events[gw].deadline_time > now():
        raise GameweekNotLive(gw)
    refused = events[gw].finished and not force
    run = await create_run(session, RunKind.league, target_id=league_id, gameweek=gw, now=now())
    tried_before = failed_in_pass if failed_in_pass is not None else set[int]()
    stored_now: list[int] = []

    async def work() -> RunStatus:
        entries = await _read_standings(client, league_id, size_cap)
        if len(entries) > size_cap:  # it grew since the entry was fetched
            league.eligibility, league.size = LeagueEligibility.skipped_size, len(entries)
            return RunStatus.complete
        await _store_standings(session, league_id, gw, entries, me, now())
        await session.commit()

        rivals = [entry_id for entry_id in entries if entry_id != me]
        stored = await _read_stored(session, gw, rivals)
        failed: list[int] = []
        reason = "they failed earlier in this pass"
        failures_in_a_row = 0
        for rival in rivals:
            if rival in stored:
                continue
            if refused or rival in tried_before or failures_in_a_row == FAILURES_IN_A_ROW:
                failed.append(rival)
                continue
            try:
                picks = await client.get_entry_picks(rival, gw)
                failures_in_a_row = 0
                # FPL can make its substitutions before it calls the gameweek finished.
                if picks.automatic_subs and not force:
                    raise RunFailed("substituted: these are no longer the picks of the deadline")
                await _store_rival(session, rival, gw, picks)
                await session.commit()
            except FplNotFound:  # that is an answer, not an outage
                reason = "no_picks"
            except FplError as error:
                failures_in_a_row += 1
                reason = str(error)
            except RunFailed as error:
                reason = str(error)
            else:
                stored_now.append(rival)
                continue
            logger.warning("league %s gameweek %s entry %s: %s", league_id, gw, rival, reason)
            failed.append(rival)
            tried_before.add(rival)

        run.failed_entry_ids = failed
        if not failed:
            return RunStatus.complete
        if refused:
            reason = _finished(gw)
            message = "league %s: gameweek_finished, picks of %s entries were not fetched"
            logger.warning(message, league_id, len(failed))
        if len(failed) < len(rivals):
            return RunStatus.partial
        await session.commit()  # the failed run keeps its list
        raise RunFailed(f"no picks of any other entry could be stored: {reason}")

    try:
        return await execute_run(session, client, run, work, now=now)
    finally:
        # Also after a failure: the standings and some picks may have been stored.
        await rebuild_league_snapshots(
            session,
            redis,
            league_id=league_id,
            gameweek=gw,
            manager_ids_stored=stored_now,
            computed_at=now().replace(microsecond=0),
        )
        await session.commit()


def _finished(gw: int) -> str:
    return f"gameweek {gw} has finished, so FPL no longer sends its deadline picks"


async def _read_standings(
    client: FplClient, league_id: int, size_cap: int
) -> dict[int, StandingsResult]:
    """Every entry of the league by id, or the first ones when there are more than the cap."""
    entries: dict[int, StandingsResult] = {}
    async for page in client.iter_standings(league_id):
        entries |= {result.entry: result for result in page.standings.results}
        if len(entries) > size_cap:
            break
    return entries


async def _store_standings(
    session: AsyncSession,
    league_id: int,
    gw: int,
    entries: dict[int, StandingsResult],
    me: int,
    now: datetime,
) -> None:
    managers = [
        Manager(
            id=entry.entry,
            entry_name=entry.entry_name,
            player_name=entry.player_name,
            is_me=False,
            updated_at=now,
        )
        for entry in entries.values()
        if entry.entry != me
    ]
    rows = [
        LeagueEntry(
            league_id=league_id,
            manager_id=entry.entry,
            gameweek=gw,
            rank=entry.rank,
            last_rank=entry.last_rank,
            total=entry.total,
            event_total=entry.event_total,
        )
        for entry in entries.values()
    ]
    await upsert(session, managers, keep={"started_event"})
    await upsert(session, rows)


async def _read_stored(session: AsyncSession, gw: int, managers: list[int]) -> set[int]:
    """Those of `managers` whose picks for the gameweek are stored."""
    return set(
        await session.exec(
            select(GameweekPick.manager_id)
            .where(GameweekPick.gameweek == gw, col(GameweekPick.manager_id).in_(managers))
            .distinct()
        )
    )


async def _store_rival(
    session: AsyncSession, entry_id: int, gw: int, picks: EntryPicksResponse
) -> None:
    """Raises `RunFailed`, with nothing written, for a player or a chip DeltaXI does not know."""
    await read_positions(session, picks)
    with known_values():
        gameweek = gameweek_row(entry_id, picks.entry_history, picks.active_chip)
    await upsert(session, [gameweek])
    await store_picks(session, entry_id, gw, picks.picks)
