"""The manager's classic leagues: which can be analysed, and the squads of everyone in them."""

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from redis.asyncio import Redis
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import upsert
from app.fpl_client import (
    ClassicLeagueRef,
    EntryPicksResponse,
    EntryResponse,
    Event,
    FplClient,
    FplError,
    FplNotFound,
    Pick,
    StandingsResult,
)
from app.gameweeks import missing_earlier_squad, read_stored_chips
from app.ingest import GameweekNotLive, StandingsNotStored
from app.ingest.lineup import deadline_lineup
from app.ingest.reference import current_event
from app.ingest.runs import RunFailed, create_run, execute_run, known_values, utc_now
from app.ingest.squads import gameweek_row, read_positions, store_picks
from app.models import (
    ChipName,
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
NO_PICKS = "no_picks"  # FPL has none for the entry
SUBSTITUTED = "substituted"
NOTHING_STORED = "no picks of any other entry could be stored: "
TRIED_BEFORE = "they failed earlier"
EARLIER_SQUAD_MAX_REQUESTS = 2  # for one rival in one run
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


@dataclass
class LeaguePass:
    """What one pass over the leagues has done so far, and what it knew before."""

    runs: list[IngestionRun] = field(default_factory=list[IngestionRun])
    refused: list[StandingsNotStored] = field(default_factory=list[StandingsNotStored])
    failed: set[int] = field(default_factory=set[int])  # entries, not tried again
    restored: set[int] = field(default_factory=set[int])  # entries, stored with `force`
    refused_for_good: set[int] = field(default_factory=set[int])  # entries, of the failed ones
    # Entries whose squad from before a Free Hit could not be read, not asked for again.
    no_earlier_squad: set[int] = field(default_factory=set[int])
    fpl_is_down: bool = False  # so no earlier squad is asked for any more
    created: set[UUID] = field(default_factory=set[UUID])  # the ids of the runs, open ones too


def require_live(events: Iterable[Event], gw: int, now: datetime) -> Event:
    """The gameweek, or `GameweekNotLive` when it does not exist or its deadline is to come."""
    for event in events:
        if event.id == gw and event.deadline_time <= now:
            return event
    raise GameweekNotLive(gw)


async def read_standing_entries(
    session: AsyncSession, gw: int, league_id: int | None = None
) -> list[int]:
    """The stored entries of the league, or of any league, for the gameweek, the leader first."""
    query = select(LeagueEntry.manager_id).where(LeagueEntry.gameweek == gw)
    if league_id is not None:
        query = query.where(LeagueEntry.league_id == league_id)
    ordered = query.order_by(col(LeagueEntry.rank), col(LeagueEntry.manager_id))
    return list(await session.exec(ordered))


async def ingest_leagues(
    session: AsyncSession,
    client: FplClient,
    redis: Redis,
    leagues: Iterable[MiniLeague],
    gw: int,
    *,
    size_cap: int,
    force: bool = False,
    this_pass: LeaguePass | None = None,
    now: Callable[[], datetime] = utc_now,
) -> LeaguePass:
    """One pass over the eligible ones of `leagues`, the smallest first.

    A league that is refused for want of stored standings does not stop the others. `this_pass` is
    given to leave out entries that are known to fail, or to have what was done after an error.
    """
    eligible = [
        (league.size, league.id)
        for league in leagues
        if league.eligibility == LeagueEligibility.eligible
    ]
    this_pass = this_pass or LeaguePass()
    for _, league_id in sorted(eligible):
        try:
            run = await ingest_league(
                session,
                client,
                redis,
                league_id,
                gw,
                size_cap=size_cap,
                force=force,
                this_pass=this_pass,
                now=now,
            )
        except StandingsNotStored as error:
            logger.warning("%s", error)
            this_pass.refused.append(error)
        else:
            this_pass.runs.append(run)
    return this_pass


async def ingest_league(
    session: AsyncSession,
    client: FplClient,
    redis: Redis,
    league_id: int,
    gw: int,
    *,
    size_cap: int,
    force: bool = False,
    this_pass: LeaguePass | None = None,
    now: Callable[[], datetime] = utc_now,
) -> IngestionRun:
    """Store the standings of an eligible league and the picks of everyone in it but me.

    Picks that are already stored are not fetched again. Only the lineup of the deadline is ever
    stored: a finished gameweek and a squad FPL has substituted are refused, or with `force`
    fetched and restored. The entries that failed in `this_pass` are not tried, and those that
    fail or are restored here are added.

    FPL sends the standings of today only. For a gameweek before the current one the stored ones
    are used, and never changed. For the current one, the squad that FPL has given back to a rival
    after a Free Hit is fetched too; whether that succeeds does not change how the run ends.

    `session` comes from `open_session` and has nothing pending; my own entry is stored. Raises
    `GameweekNotLive`, `StandingsNotStored`, `RunInProgress`, or `ValueError` for a league that is
    not eligible.
    """
    league = await session.get(MiniLeague, league_id, populate_existing=True)
    if league is None or league.eligibility != LeagueEligibility.eligible:
        raise ValueError(f"league {league_id} is not a stored, eligible league")
    me = await read_my_id(session)
    events = (await client.get_bootstrap()).events
    started = now()
    refused = require_live(events, gw, started).finished and not force
    members: list[int] | None = None
    if gw != current_event(events, started):
        members = await read_standing_entries(session, gw, league_id)
        if not members:
            raise StandingsNotStored(gw, league_id)
    this_pass = this_pass or LeaguePass()
    run = await create_run(
        session,
        RunKind.league,
        target_id=league_id,
        gameweek=gw,
        now=started,
        created=this_pass.created,
    )
    tried_before, refused_for_good = this_pass.failed, this_pass.refused_for_good
    restored_now: list[int] = []
    stored_now: list[int] = []

    async def work() -> RunStatus:
        entries = members
        if entries is None:
            standings = await _read_standings(client, league_id, size_cap)
            if len(standings) > size_cap:  # it grew since the entry was fetched
                league.eligibility, league.size = LeagueEligibility.skipped_size, len(standings)
                return RunStatus.complete
            await _store_standings(session, league_id, gw, standings, me, now())
            await session.commit()
            entries = list(standings)

        rivals = [entry_id for entry_id in entries if entry_id != me]
        stored = await _read_stored(session, gw, rivals)
        failed: list[int] = []
        reason = TRIED_BEFORE
        may_change: str | None = None  # the last reason that another try could remove
        failures_in_a_row = 0
        for rival in rivals:
            if rival in stored:
                continue
            if refused or rival in tried_before or failures_in_a_row == FAILURES_IN_A_ROW:
                failed.append(rival)
                if refused:
                    refused_for_good.add(rival)
                elif rival in tried_before:
                    may_change = may_change or TRIED_BEFORE
                continue
            try:
                picks = await client.get_entry_picks(rival, gw)
                failures_in_a_row = 0
                lineup = deadline_lineup(picks, await read_positions(session, picks))
                restored = lineup != picks.picks
                # FPL can make its substitutions before it calls the gameweek finished.
                if restored and not force:
                    raise RunFailed(f"{SUBSTITUTED}: these are no longer the picks of the deadline")
                await _store_rival(session, rival, gw, picks, lineup)
                await session.commit()
            except FplNotFound:  # that is an answer, not an outage
                reason = NO_PICKS
                refused_for_good.add(rival)
            except FplError as error:
                failures_in_a_row += 1
                reason = may_change = str(error)
            except RunFailed as error:
                reason = str(error)
                if reason.startswith(SUBSTITUTED):
                    refused_for_good.add(rival)
                else:
                    may_change = reason
            else:
                stored_now.append(rival)
                if restored:
                    restored_now.append(rival)
                continue
            logger.warning("league %s gameweek %s entry %s: %s", league_id, gw, rival, reason)
            failed.append(rival)
            tried_before.add(rival)

        if failures_in_a_row == FAILURES_IN_A_ROW:
            this_pass.fpl_is_down = True
        if members is None:
            await _fetch_earlier_squads(session, client, gw, rivals, this_pass)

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
        raise RunFailed(NOTHING_STORED + (may_change or reason))

    try:
        return await execute_run(session, client, run, work, now=now)
    finally:
        # Also after a failure: the standings and some picks may have been stored.
        this_pass.restored.update(restored_now)
        if force:
            message = "league %s gameweek %s: %s squads restored to their deadline lineup"
            logger.info(message, league_id, gw, len(restored_now))
        await rebuild_league_snapshots(
            session,
            redis,
            league_id=league_id,
            gameweek=gw,
            manager_ids_stored=stored_now,
            computed_at=now().replace(microsecond=0),
        )
        await session.commit()


# --- After a rival's Free Hit ---


async def read_rivals_to_restore(session: AsyncSession, gw: int) -> list[int]:
    """The rivals of any eligible league who played Free Hit and whose squad before is missing."""
    found = await session.exec(
        select(LeagueEntry.manager_id)
        .join(MiniLeague, col(MiniLeague.id) == LeagueEntry.league_id)
        .join(Manager, col(Manager.id) == LeagueEntry.manager_id)
        .where(
            LeagueEntry.gameweek == gw,
            MiniLeague.eligibility == LeagueEligibility.eligible,
            col(Manager.is_me).is_(False),
        )
        .distinct()
    )
    rivals = sorted(found)
    chips = await read_stored_chips(session, rivals, gw)
    return [rival for rival in rivals if missing_earlier_squad(chips.get(rival, {}), gw)]


async def restore_earlier_squads(
    session: AsyncSession,
    client: FplClient,
    gw: int,
    *,
    now: Callable[[], datetime] = utc_now,
    created: set[UUID] | None = None,
) -> IngestionRun:
    """One run for the squads that rivals had before a Free Hit in `gw`, and for nothing else.

    It is a league run without a league, so no league reads its outcome as its own: complete when
    none is missing any more, partial when some still are, and failed when none could be stored.
    Raises `RunInProgress`.
    """
    run = await create_run(
        session, RunKind.league, target_id=None, gameweek=gw, now=now(), created=created
    )

    async def work() -> RunStatus:
        rivals = await read_rivals_to_restore(session, gw)
        stored, reason = await _fetch_earlier_squads(session, client, gw, rivals, LeaguePass())
        left = await read_rivals_to_restore(session, gw)
        if not left:
            return RunStatus.complete
        if stored:
            return RunStatus.partial
        raise RunFailed(
            f"the squads of {len(left)} rivals before their Free Hit of gameweek {gw} "
            f"could not be read: {reason}"
        )

    return await execute_run(session, client, run, work, now=now)


async def _fetch_earlier_squads(
    session: AsyncSession,
    client: FplClient,
    gw: int,
    rivals: Iterable[int],
    this_pass: LeaguePass,
) -> tuple[int, str | None]:
    """Store the missing squads that a Free Hit in `gw` gave back to `rivals`.

    Returns how many were stored, and why the last of the others was not. A failure is logged,
    never raised, and `this_pass` remembers it. An outage ends it for the whole pass; a rival
    without a squad, or with an impossible one, does not.
    """
    if this_pass.fpl_is_down:
        return 0, None
    rivals = [rival for rival in rivals if rival not in this_pass.no_earlier_squad]
    chips = await read_stored_chips(session, rivals, gw)
    stored, reason = 0, None
    for rival in rivals:
        theirs = chips.get(rival, {})
        for _ in range(EARLIER_SQUAD_MAX_REQUESTS):
            missing = missing_earlier_squad(theirs, gw)
            if missing is None:
                break
            try:
                picks = await client.get_entry_picks(rival, missing)
                # That gameweek has finished, so FPL has made its substitutions.
                lineup = deadline_lineup(picks, await read_positions(session, picks))
                await _store_rival(session, rival, missing, picks, lineup)
                await session.commit()
            except (FplError, RunFailed) as error:
                reason = NO_PICKS if isinstance(error, FplNotFound) else str(error)
                message = "earlier_squad: gameweek %s entry %s: %s"
                logger.warning(message, missing, rival, reason)
                this_pass.no_earlier_squad.add(rival)
                if isinstance(error, FplError) and not isinstance(error, FplNotFound):
                    this_pass.fpl_is_down = True
                    return stored, reason
                break
            stored += 1
            theirs[missing] = None if picks.active_chip is None else ChipName(picks.active_chip)
    return stored, reason


def _finished(gw: int) -> str:
    return f"gameweek {gw} has finished, so FPL no longer sends its deadline picks"


def is_refused_for_good(run: IngestionRun) -> bool:
    """Whether a league run failed only for reasons that asking FPL again cannot change."""
    if run.gameweek is None or run.error is None or not run.error.startswith(NOTHING_STORED):
        return False
    reason = run.error.removeprefix(NOTHING_STORED)
    return reason.startswith((NO_PICKS, SUBSTITUTED, _finished(run.gameweek)))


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
    session: AsyncSession, entry_id: int, gw: int, picks: EntryPicksResponse, lineup: list[Pick]
) -> None:
    """Raises `RunFailed`, with nothing written, for a chip DeltaXI does not know."""
    with known_values():
        gameweek = gameweek_row(entry_id, picks.entry_history, picks.active_chip)
    await upsert(session, [gameweek])
    await store_picks(session, entry_id, gw, lineup)
