"""The stored results the API serves.

A squad report is a `Report` row, one for each distinct set of facts. The refresh job writes them
with `refresh_report`; a request only reads them.

League metrics live in Redis under `metrics:{league_id}:{gameweek}`. They are only a copy: the
picks in PostgreSQL are the source, so without Redis everything is computed from them again.
"""

import asyncio
import logging
from collections.abc import Collection
from datetime import datetime
from decimal import Decimal

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.metrics import (
    LeagueMetrics,
    MissingPicksError,
    NoPicksError,
    PickRow,
    league_metrics,
)
from app.models import (
    GameweekPick,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    MiniLeague,
    NarrativeStatus,
    Report,
)
from app.report.facts import build_squad_facts, facts_hash

logger = logging.getLogger(__name__)

REDIS_TIMEOUT_SECONDS = 0.5


def _key(league_id: int, gameweek: int) -> str:
    return f"metrics:{league_id}:{gameweek}"


async def read_snapshot(redis: Redis, league_id: int, gameweek: int) -> LeagueMetrics | None:
    """The stored metrics, or None when there are none that can be read."""
    key = _key(league_id, gameweek)
    try:
        async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
            stored = await redis.get(key)
    except (RedisError, OSError) as error:  # TimeoutError is an OSError
        logger.warning("cannot read %s: %r", key, error)
        return None
    if stored is None:
        return None
    try:
        return LeagueMetrics.model_validate_json(stored)
    except ValidationError as error:
        logger.warning("ignoring an unreadable %s: %s", key, error)
        return None


async def write_snapshot(redis: Redis, metrics: LeagueMetrics) -> None:
    """Replace the stored metrics. If that fails, remove the old ones, which are now outdated.

    A Redis failure is logged, not raised.
    """
    key = _key(metrics.league_id, metrics.gameweek)
    try:
        async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
            await redis.set(key, metrics.model_dump_json())
        return
    except (RedisError, OSError) as error:
        logger.warning("cannot write %s: %r", key, error)
    await _remove_snapshot(redis, metrics.league_id, metrics.gameweek)


async def _remove_snapshot(redis: Redis, league_id: int, gameweek: int) -> None:
    key = _key(league_id, gameweek)
    try:
        async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
            removed = await redis.delete(key)
        if removed:
            logger.warning("removed the outdated %s", key)
    except (RedisError, OSError) as error:
        logger.warning("cannot remove %s, which may be outdated: %r", key, error)


async def read_my_id(session: AsyncSession) -> int:
    return (await session.exec(select(Manager.id).where(Manager.is_me))).one()


async def read_picks(
    session: AsyncSession, gameweek: int, manager_ids: Collection[int]
) -> list[PickRow]:
    """Every stored pick of these managers."""
    rows = await session.exec(
        select(
            GameweekPick.manager_id,
            GameweekPick.element_id,
            GameweekPick.multiplier,
            GameweekPick.position,
        ).where(GameweekPick.gameweek == gameweek, col(GameweekPick.manager_id).in_(manager_ids))
    )
    return [
        PickRow(manager_id=manager, element_id=element, multiplier=multiplier, position=position)
        for manager, element, multiplier, position in rows
    ]


async def compute_metrics(
    session: AsyncSession, league_id: int, gameweek: int, computed_at: datetime
) -> LeagueMetrics:
    """The metrics from the stored picks. Raises NoPicksError or MissingPicksError."""
    entries = await session.exec(
        select(LeagueEntry.manager_id).where(
            LeagueEntry.league_id == league_id, LeagueEntry.gameweek == gameweek
        )
    )
    expected_entry_ids = entries.all()
    picks = await read_picks(session, gameweek, expected_entry_ids)
    me = await read_my_id(session)
    if picks and me not in expected_entry_ids:  # FPL lists a new member one gameweek later
        raise MissingPicksError(me)
    return league_metrics(league_id, gameweek, picks, me, expected_entry_ids, computed_at)


async def rebuild_league_snapshots(
    session: AsyncSession,
    redis: Redis,
    *,
    league_id: int,
    gameweek: int,
    manager_ids_stored: Collection[int],
    computed_at: datetime,
) -> None:
    """Refresh the snapshots a finished league run may have changed.

    That is the league itself, whose standings were stored, and every other eligible league with a
    manager whose picks were stored. A league whose metrics cannot be computed is left without a
    snapshot, and does not stop the others.
    """
    affected = await session.exec(
        select(LeagueEntry.league_id)
        .join(MiniLeague, col(MiniLeague.id) == LeagueEntry.league_id)
        .where(
            LeagueEntry.gameweek == gameweek,
            MiniLeague.eligibility == LeagueEligibility.eligible,
            or_(
                LeagueEntry.league_id == league_id,
                col(LeagueEntry.manager_id).in_(manager_ids_stored),
            ),
        )
        .distinct()
    )
    for affected_id in affected.all():
        try:
            metrics = await compute_metrics(session, affected_id, gameweek, computed_at)
        except (NoPicksError, MissingPicksError) as error:
            logger.info("no metrics for league %s gameweek %s: %s", affected_id, gameweek, error)
        except ValueError as error:  # stored picks that cannot be right
            logger.error("no metrics for league %s gameweek %s: %s", affected_id, gameweek, error)
        else:
            await write_snapshot(redis, metrics)
            continue
        await _remove_snapshot(redis, affected_id, gameweek)


async def read_report(session: AsyncSession, manager_id: int, gameweek: int) -> Report | None:
    """The report on `gameweek` whose facts were built last."""
    newest_first = (
        select(Report)
        .where(Report.manager_id == manager_id, Report.gameweek == gameweek)
        .order_by(col(Report.generated_at).desc())
        .limit(1)
    )
    return (await session.exec(newest_first)).first()


async def refresh_report(
    session: AsyncSession,
    manager_id: int,
    gameweek: int,
    *,
    tough_run_fdr: Decimal,
    generated_at: datetime,
) -> Report:
    """Build the facts for `gameweek` and make their row the newest. The caller commits.

    Unchanged facts keep their row and only record the new fetch times. Facts seen before the
    newest ones get their old row back, dated `generated_at`. A stored narrative is never touched.
    Raises what `build_squad_facts` raises, with nothing written.
    """
    built = await build_squad_facts(session, manager_id, gameweek, tough_run_fdr=tough_run_fdr)
    facts, digest = built.model_dump(mode="json"), facts_hash(built)
    newest = await read_report(session, manager_id, gameweek)
    if newest is not None and newest.facts_hash == digest:
        newest.facts = facts
        await session.flush()
        return newest
    stored = await session.exec(
        insert(Report)
        .values(
            manager_id=manager_id,
            gameweek=gameweek,
            squad_as_of_gameweek=built.squad_as_of_gameweek,
            facts=facts,
            facts_hash=digest,
            summary_status=NarrativeStatus.not_requested,
            generated_at=generated_at,
        )
        .on_conflict_do_update(
            index_elements=["manager_id", "gameweek", "facts_hash"],
            set_={"facts": facts, "generated_at": generated_at},
        )
        .returning(Report),
        execution_options={"populate_existing": True},
    )
    report: Report = stored.scalars().one()
    return report
