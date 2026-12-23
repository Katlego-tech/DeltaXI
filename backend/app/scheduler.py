"""Keeps the stored data current without anyone asking: one task inside the app.

A tick looks at what the database says has been done, and does what is due: the reference data
every 12 hours; after a deadline, once FPL shows the squads, everything for the new gameweek; and
the facts of the report and the strategies whenever the rows behind them are newer.

What a scheduler remembers itself may be lost at any time: that costs a request or two, no data.
"""

import asyncio
import logging
import traceback
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import takewhile
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import TtlCache
from app.config import Settings
from app.db import open_session
from app.errors import DATABASE_UNREACHABLE
from app.fpl_client import (
    BOOTSTRAP_KEY,
    BOOTSTRAP_TTL_SECONDS,
    FplClient,
    FplError,
    FplNotFound,
)
from app.freshness import INGESTED
from app.gameweeks import current_gameweek
from app.ingest import RunInProgress
from app.ingest.entry import read_missing_squad, refresh_entry, restore_squad_before
from app.ingest.leagues import (
    LeaguePass,
    discover_leagues,
    ingest_leagues,
    is_refused_for_good,
    read_rivals_to_restore,
    restore_earlier_squads,
)
from app.ingest.reference import refresh_reference
from app.ingest.runs import ACTIVE, fail_interrupted_runs, utc_now
from app.models import (
    Gameweek,
    IngestionRun,
    LeagueEligibility,
    MiniLeague,
    RunKind,
    RunStatus,
    StrategyResult,
)
from app.report.facts import LAST_GAMEWEEK, IncompleteData, NoSquadYet
from app.snapshots import refresh_report
from app.strategies import Thresholds
from app.strategies.store import refresh_strategies

logger = logging.getLogger(__name__)

TICK_SECONDS = 60
POLL_EVERY = timedelta(seconds=60)
SLOW_POLL_AFTER = timedelta(minutes=120)
SLOW_POLL_EVERY = timedelta(seconds=600)
RETRY_AFTER = timedelta(minutes=5)
MAX_RETRIES = 12
REFRESH_BUDGET = timedelta(seconds=60)
REFERENCE_MAX_AGE = timedelta(seconds=BOOTSTRAP_TTL_SECONDS)


@dataclass
class _Polling:
    gameweek: int
    since: datetime
    last: datetime


@dataclass(frozen=True)
class _GoLive:
    gameweek: int
    at: datetime  # when FPL first answered with my squad
    reference_from: datetime  # older reference data does not belong to this deadline


@dataclass
class _Leagues:
    gameweek: int
    mine: frozenset[int] | None = None  # a league I have left stays stored, so only FPL can tell
    tries: int = 0  # at asking FPL which are mine
    last_try: datetime | None = None  # when it ended
    refused: set[int] = field(default_factory=set[int])  # entries, for reasons that will not change


class Scheduler:
    """`cache` is the one `client` uses. The clock and the sleep are the caller's to replace."""

    def __init__(
        self,
        settings: Settings,
        engine: AsyncEngine,
        redis: Redis,
        cache: TtlCache,
        client: FplClient,
        *,
        now: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._engine = engine
        self._redis = redis
        self._cache = cache
        self._client = client
        self._now = now
        self._sleep = sleep
        self._polling: _Polling | None = None
        self._golive: _GoLive | None = None
        self._leagues = _Leagues(gameweek=0)
        self._own_runs: set[UUID] = set()  # those of the last tick, or since one could not end
        self._facts_built = False  # since the start: the thresholds may have changed
        self._no_squad_after: UUID | None = None  # the newest run when there was no squad to report

    async def run(self) -> None:
        """Tick once a minute until cancelled. No error of a tick ends the loop."""
        if self._settings.entry_id is None:
            logger.info("scheduler: nothing to do, DELTAXI_ENTRY_ID is not set")
            return
        recovered = False
        while True:
            try:
                if not recovered:
                    async with open_session(self._engine) as session:
                        await fail_interrupted_runs(session, now=self._now())
                    recovered = True
                await self.tick()
            except RunInProgress as error:  # started from the command line
                logger.info("scheduler: %s", error)
            except FplError as error:
                logger.warning("scheduler: %s", error)
            except DATABASE_UNREACHABLE as error:
                logger.warning("scheduler: database down: %s", type(error).__name__)
            except Exception as error:
                # Where it happened, without its text, which can quote stored rows.
                where = "".join(traceback.format_tb(error.__traceback__))
                logger.error("scheduler: unexpected %s\n%s", type(error).__name__, where)
            await self._sleep(TICK_SECONDS)

    async def tick(self) -> None:
        """Do everything that is due now, one thing after the other."""
        me = self._settings.entry_id
        if me is None:
            return
        async with open_session(self._engine) as session:
            await self._fail_own_open_runs(session)
            await self._refresh_reference_if_due(session, me)
            gameweek = await current_gameweek(session, self._now())
            if gameweek == 0:
                return
            entry_runs = await _read_runs(session, RunKind.entry, me, gameweek)
            just_done = False
            if not _is_complete(entry_runs):
                just_done = await self._refresh_entry_if_live(session, me, gameweek, entry_runs)
                if not just_done:
                    return
            else:
                await self._restore_squad_if_due(session, me, gameweek, entry_runs)
            await self._ingest_due_leagues(session, me, gameweek)
            await self._restore_rival_squads_if_due(session, gameweek)
            if just_done:
                await self._log_an_overrun(session, gameweek)
        if gameweek < LAST_GAMEWEEK:
            async with open_session(self._engine) as session:
                await self._build_facts_if_due(session, me, gameweek)

    async def _fail_own_open_runs(self, session: AsyncSession) -> None:
        """Ticks do not overlap, so a run of an earlier one that is open has lost its end."""
        if self._own_runs:
            await fail_interrupted_runs(session, now=self._now(), only=self._own_runs)
            self._own_runs.clear()

    # --- Reference data ---

    async def _refresh_reference_if_due(self, session: AsyncSession, me: int) -> None:
        now = self._now()
        gameweek = await current_gameweek(session, now)
        runs = await _read_runs(session, RunKind.reference, None, gameweek or None)
        failed = bool(runs) and runs[0].status == RunStatus.failed
        force = await self._is_older_than_golive(session, me, gameweek)
        if not (force or failed or await self._is_reference_old(session, now)):
            return
        if self._golive and self._golive.gameweek == gameweek:
            # The refresh that belongs to the deadline has its own retries.
            runs = [run for run in runs if run.started_at >= self._golive.at]
        # It never stops for good: without new reference data the gameweek may never advance.
        if _may_run(runs, now, afterwards_every=REFERENCE_MAX_AGE):
            await self._refresh_reference(session, force=force)

    async def _refresh_reference(self, session: AsyncSession, *, force: bool) -> None:
        await refresh_reference(
            session,
            self._client,
            self._cache,
            force=force,
            now=self._now,
            created=self._own_runs,
        )

    async def _is_reference_old(self, session: AsyncSession, now: datetime) -> bool:
        """Also when another process has cached a newer body than the one that is stored."""
        fetched_at = (await session.exec(select(func.max(Gameweek.updated_at)))).one()
        old = fetched_at is None or now - fetched_at > REFERENCE_MAX_AGE
        return old or not await self._has_bootstrap()

    async def _has_bootstrap(self) -> bool:
        return await self._cache.get(BOOTSTRAP_KEY) is not None

    async def _is_older_than_golive(self, session: AsyncSession, me: int, gameweek: int) -> bool:
        """Whether the refresh that belongs to this deadline has yet to succeed."""
        if gameweek == 0:
            return False
        stored = select(Gameweek.updated_at).where(Gameweek.id == gameweek)
        fetched_at = (await session.exec(stored)).one()
        if self._golive and self._golive.gameweek == gameweek:
            return fetched_at < self._golive.reference_from
        # An entry run is started only once FPL shows the squads.
        seen_live = bool(await _read_runs(session, RunKind.entry, me, gameweek))
        return seen_live and fetched_at < await _read_deadline(session, gameweek)

    # --- After a deadline ---

    async def _refresh_entry_if_live(
        self, session: AsyncSession, me: int, gameweek: int, runs: Sequence[IngestionRun]
    ) -> bool:
        """Fetch my squad as soon as FPL has it. True when it is stored."""
        if not _may_run(runs, self._now()):
            return False
        if self._golive is None or self._golive.gameweek != gameweek:
            if not await self._is_live(me, gameweek):
                return False
            at = self._now()
            # An earlier run means that this was seen before a restart.
            since = await _read_deadline(session, gameweek) if runs else at
            self._golive = _GoLive(gameweek, at, reference_from=since)
            logger.info("golive gameweek=%s golive_at=%s", gameweek, at.isoformat())
            if await self._is_older_than_golive(session, me, gameweek):
                await self._refresh_reference(session, force=True)
        if not await self._has_bootstrap():  # FPL went down again: the reference data comes first
            return False
        leagues: list[MiniLeague] = []
        run = await refresh_entry(
            session,
            self._client,
            me,
            size_cap=self._settings.league_size_cap,
            now=self._now,
            discovered=leagues,
            created=self._own_runs,
        )
        if run.status != RunStatus.complete:
            return False
        self._known_leagues(gameweek).mine = frozenset(league.id for league in leagues)
        return True

    async def _restore_squad_if_due(
        self, session: AsyncSession, me: int, gameweek: int, runs: Sequence[IngestionRun]
    ) -> None:
        """Fetch the squad a Free Hit gave back when that alone is missing. Nothing waits for it.

        Like the reference stage it never stops for good: until the next deadline there is no
        report without that squad.
        """
        if not _may_run(runs, self._now(), afterwards_every=REFERENCE_MAX_AGE):
            return
        missing = await read_missing_squad(session, me, gameweek)
        if missing is None or not await self._has_bootstrap():
            return
        await restore_squad_before(
            session, self._client, me, gameweek, missing, now=self._now, created=self._own_runs
        )

    async def _is_live(self, me: int, gameweek: int) -> bool:
        if not self._may_poll(gameweek):
            return False
        try:
            await self._client.get_entry_picks(me, gameweek)
        except FplNotFound:  # not yet
            return False
        except FplError as error:
            logger.warning("scheduler: cannot ask for gameweek %s: %s", gameweek, error)
            return False
        return True

    def _may_poll(self, gameweek: int) -> bool:
        """Whether FPL may be asked for my squad now. If so, it counts as asked."""
        now = self._now()
        polling = self._polling
        if polling is None or polling.gameweek != gameweek:
            self._polling = _Polling(gameweek, since=now, last=now)
            return True
        slow = now - polling.since >= SLOW_POLL_AFTER
        if now - polling.last < (SLOW_POLL_EVERY if slow else POLL_EVERY):
            return False
        polling.last = now
        return True

    async def _log_an_overrun(self, session: AsyncSession, gameweek: int) -> None:
        if self._golive is None:
            return
        totals = select(
            func.max(IngestionRun.finished_at), func.sum(IngestionRun.request_count)
        ).where(IngestionRun.gameweek == gameweek)
        finished_at, request_count = (await session.exec(totals)).one()
        if finished_at is None or finished_at - self._golive.at <= REFRESH_BUDGET:
            return
        logger.warning(
            "budget_exceeded gameweek=%s golive_at=%s finished_at=%s elapsed_s=%.1f "
            "request_count=%s",
            gameweek,
            self._golive.at.isoformat(),
            finished_at.isoformat(),
            (finished_at - self._golive.at).total_seconds(),
            request_count,
        )

    # --- Leagues ---

    async def _ingest_due_leagues(self, session: AsyncSession, me: int, gameweek: int) -> None:
        known = self._known_leagues(gameweek)
        due = await _read_due_leagues(session, gameweek, self._now(), known.refused)
        if not due or not await self._has_bootstrap():
            return
        if known.mine is None:
            known.mine = await self._find_my_leagues(session, me, known)
            if known.mine is None:
                return
            due = await _read_due_leagues(session, gameweek, self._now(), known.refused)
        await ingest_leagues(
            session,
            self._client,
            self._redis,
            [league for league in due if league.id in known.mine],
            gameweek,
            size_cap=self._settings.league_size_cap,
            # The sets are shared, so an error halfway loses nothing.
            this_pass=LeaguePass(
                failed=set(known.refused),
                refused_for_good=known.refused,
                created=self._own_runs,
            ),
            now=self._now,
        )

    async def _restore_rival_squads_if_due(self, session: AsyncSession, gameweek: int) -> None:
        """Fetch the squads that Free Hits gave back to rivals, where a league run could not.

        As with my own squad, nothing waits for it and it never stops for good.
        """
        now = self._now()
        runs = await _read_runs(session, RunKind.league, None, gameweek)
        if not _may_run(runs, now, afterwards_every=REFERENCE_MAX_AGE):
            return
        # The league runs ask too, so this is a retry of the last of them.
        last_end = await _read_last_league_end(session, gameweek)
        if last_end is None or now - last_end < RETRY_AFTER:
            return
        if not await read_rivals_to_restore(session, gameweek) or not await self._has_bootstrap():
            return
        await restore_earlier_squads(
            session, self._client, gameweek, now=self._now, created=self._own_runs
        )

    def _known_leagues(self, gameweek: int) -> _Leagues:
        if self._leagues.gameweek != gameweek:
            self._leagues = _Leagues(gameweek)
        return self._leagues

    async def _find_my_leagues(
        self, session: AsyncSession, me: int, known: _Leagues
    ) -> frozenset[int] | None:
        """Needed after a restart. None when FPL may not be asked now, or does not answer."""
        waited = known.last_try is None or self._now() - known.last_try >= RETRY_AFTER
        if known.tries == MAX_RETRIES or not waited:
            return None
        known.tries += 1
        try:
            found = await discover_leagues(
                session,
                self._client,
                me,
                size_cap=self._settings.league_size_cap,
                now=self._now(),
            )
            await session.commit()
        except FplError as error:
            logger.warning("scheduler: cannot ask for the leagues: %s", error)
            return None
        finally:
            known.last_try = self._now()
        return frozenset(league.id for league in found)

    # --- Facts ---

    async def _build_facts_if_due(self, session: AsyncSession, me: int, gameweek: int) -> None:
        reference = await _read_last_complete(session, RunKind.reference)
        entry = await _read_last_complete(session, RunKind.entry, me, gameweek)
        if reference is None or entry is None:
            return
        newest = max(reference, entry, key=_finished_at)
        if _is_incomplete(newest) or newest.id == self._no_squad_after:
            return  # until there is new reference data, or a squad
        if self._facts_built and not await _has_newer_rows(session, me, gameweek, newest):
            return

        thresholds = Thresholds.from_settings(self._settings)
        try:
            await build_facts(session, me, gameweek, thresholds, now=self._now())
        except (IncompleteData, NoSquadYet) as error:
            logger.warning("no report for gameweek %s: %s", gameweek + 1, error)
            if isinstance(error, NoSquadYet):  # the other is kept on the run
                self._no_squad_after = newest.id
        else:
            self._facts_built = True


async def build_facts(
    session: AsyncSession, me: int, gameweek: int, thresholds: Thresholds, *, now: datetime
) -> None:
    """The facts step: store the report and the strategies for the gameweek after `gameweek`.

    The commands take this step too. `session` is a new one: an upsert does not refresh what a
    session has already read. Raises `NoSquadYet` without a complete entry run for `gameweek`, or
    `IncompleteData` once its text is stored on the newer run, where the report endpoint reads it.
    """
    entry = await _read_last_complete(session, RunKind.entry, me, gameweek)
    if entry is None:
        raise NoSquadYet(f"the squad of gameweek {gameweek} is not stored")
    reference = await _read_last_complete(session, RunKind.reference)
    runs = [run for run in (reference, entry) if run is not None]
    advised = gameweek + 1
    try:
        await refresh_report(
            session, me, advised, tough_run_fdr=thresholds.tough_run_fdr, generated_at=now
        )
        await refresh_strategies(session, me, advised, thresholds=thresholds, generated_at=now)
    except IncompleteData as error:
        max(runs, key=_finished_at).error = str(error)
        await session.commit()
        raise
    for run in runs:
        if _is_incomplete(run):
            run.error = None
    await session.commit()


@asynccontextmanager
async def running_scheduler(scheduler: Scheduler) -> AsyncIterator[None]:
    task = asyncio.create_task(scheduler.run(), name="scheduler")
    try:
        yield
    finally:
        task.cancel()
        await asyncio.wait({task})


# --- What the runs say ---


def _may_run(
    runs: Sequence[IngestionRun], now: datetime, *, afterwards_every: timedelta | None = None
) -> bool:
    """Whether a stage with these runs, the newest first, may start again.

    Once the retries are used up it may not, or only `afterwards_every` so often.
    """
    if not runs:
        return True
    if runs[0].status in ACTIVE:
        return False
    failures = list(takewhile(lambda run: run.status == RunStatus.failed, runs))
    if not failures:
        return True
    pause = RETRY_AFTER if len(failures) <= MAX_RETRIES else afterwards_every
    return pause is not None and now - _finished_at(failures[0]) >= pause


def _is_complete(runs: Sequence[IngestionRun]) -> bool:
    return any(run.status == RunStatus.complete for run in runs)


def _is_league_due(runs: Sequence[IngestionRun], now: datetime, refused: set[int]) -> bool:
    if not runs:
        return True
    newest = runs[0]
    if newest.failed_entry_ids and refused.issuperset(newest.failed_entry_ids):
        return False
    if newest.status == RunStatus.partial:
        tried = sum(run.status == RunStatus.partial for run in runs)
        return tried == 1 and now - _finished_at(newest) >= RETRY_AFTER
    if newest.status == RunStatus.complete or is_refused_for_good(newest):
        return False
    return _may_run(runs, now)


def _finished_at(run: IngestionRun) -> datetime:
    return run.finished_at or run.started_at


def _is_incomplete(run: IngestionRun) -> bool:
    return run.error is not None and IncompleteData.missing_in(run.error) is not None


async def _read_runs(
    session: AsyncSession, kind: RunKind, target_id: int | None, gameweek: int | None
) -> Sequence[IngestionRun]:
    """The newest first."""
    runs = await session.exec(
        select(IngestionRun)
        .where(
            IngestionRun.kind == kind,
            col(IngestionRun.target_id).is_not_distinct_from(target_id),
            col(IngestionRun.gameweek).is_not_distinct_from(gameweek),
        )
        .order_by(col(IngestionRun.started_at).desc())
    )
    return runs.all()


async def _read_last_league_end(session: AsyncSession, gameweek: int) -> datetime | None:
    """When the last league run for the gameweek ended, whatever its league and outcome."""
    ends = select(func.max(IngestionRun.finished_at)).where(
        IngestionRun.kind == RunKind.league, IngestionRun.gameweek == gameweek
    )
    return (await session.exec(ends)).one()


async def _read_deadline(session: AsyncSession, gameweek: int) -> datetime:
    return (await session.exec(select(Gameweek.deadline_time).where(Gameweek.id == gameweek))).one()


async def _read_last_complete(
    session: AsyncSession, kind: RunKind, target_id: int | None = None, gameweek: int | None = None
) -> IngestionRun | None:
    """Of any target or gameweek, where that is not given."""
    query = select(IngestionRun).where(
        IngestionRun.kind == kind, IngestionRun.status == RunStatus.complete
    )
    if target_id is not None:
        query = query.where(IngestionRun.target_id == target_id)
    if gameweek is not None:
        query = query.where(IngestionRun.gameweek == gameweek)
    return (
        await session.exec(query.order_by(col(IngestionRun.started_at).desc()).limit(1))
    ).first()


async def _read_due_leagues(
    session: AsyncSession, gameweek: int, now: datetime, refused: set[int]
) -> list[MiniLeague]:
    """The eligible leagues that have yet to be ingested for the gameweek, or may be again.

    `refused` are the entries that FPL is known to have no squad for, whenever it is asked.
    """
    runs: defaultdict[int | None, list[IngestionRun]] = defaultdict(list)
    newest_first = (
        select(IngestionRun)
        .where(IngestionRun.kind == RunKind.league, IngestionRun.gameweek == gameweek)
        .order_by(col(IngestionRun.started_at).desc())
    )
    for run in await session.exec(newest_first):
        runs[run.target_id].append(run)
    eligible = await session.exec(
        select(MiniLeague).where(MiniLeague.eligibility == LeagueEligibility.eligible),
        execution_options={"populate_existing": True},
    )
    return [league for league in eligible if _is_league_due(runs[league.id], now, refused)]


async def _has_newer_rows(
    session: AsyncSession, me: int, gameweek: int, newest: IngestionRun
) -> bool:
    """Whether a refresh has ended since the last facts step, which dates every row it makes."""
    league_done = await session.exec(
        select(func.max(IngestionRun.finished_at)).where(
            IngestionRun.kind == RunKind.league,
            IngestionRun.gameweek == gameweek,
            col(IngestionRun.status).in_(INGESTED),
        )
    )
    last_step = await session.exec(
        select(func.max(StrategyResult.generated_at)).where(
            StrategyResult.manager_id == me, StrategyResult.gameweek == gameweek + 1
        )
    )
    built_at, league_at = last_step.one(), league_done.one()
    changed_at = max(_finished_at(newest), league_at or _finished_at(newest))
    return built_at is None or changed_at > built_at
