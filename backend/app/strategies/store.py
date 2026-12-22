"""The stored strategy results: a `StrategyResult` row for each distinct set of facts.

The refresh job writes them with `refresh_strategies`, right after `refresh_report`; a request only
reads them. Everything is computed from stored rows: no FPL call and no model call.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.metrics import MissingPicksError, NoPicksError, leader_comparison, league_metrics
from app.models import (
    ChipPlay,
    ChipWindow,
    Fixture,
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    MiniLeague,
    NarrativeStatus,
    Player,
    PlayerGameweekSnapshot,
    RunKind,
    RunStatus,
    StrategyResult,
    Team,
)
from app.report.facts import build_squad_facts
from app.snapshots import read_picks
from app.strategies import (
    LeagueContext,
    PlayerView,
    StrategyContext,
    StrategyResultDraft,
    Thresholds,
    run_all,
)
from app.strategies._common import standing_rows

logger = logging.getLogger(__name__)


async def build_context(
    session: AsyncSession, manager_id: int, gameweek: int, thresholds: Thresholds
) -> StrategyContext:
    """What the strategies read for the advice on `gameweek`.

    Raises what `build_squad_facts` raises.
    """
    squad = await build_squad_facts(
        session, manager_id, gameweek, tough_run_fdr=thresholds.tough_run_fdr
    )
    chip_plays = await session.exec(select(ChipPlay).where(ChipPlay.manager_id == manager_id))
    players = await _read_players(session, gameweek)
    leagues = await _read_leagues(session, manager_id, squad.squad_as_of_gameweek)
    _log_left_out(leagues, players, gameweek)
    return StrategyContext(
        gameweek=gameweek,
        squad_as_of_gameweek=squad.squad_as_of_gameweek,
        squad=squad,
        players=players,
        teams=list(await session.exec(select(Team))),
        fixtures=list(await session.exec(select(Fixture))),
        chip_windows=list(await session.exec(select(ChipWindow))),
        chip_plays=list(chip_plays),
        leagues=leagues,
        league=None,
        thresholds=thresholds,
    )


async def _read_players(session: AsyncSession, gameweek: int) -> list[PlayerView]:
    """Every player with a snapshot for `gameweek`. Another gameweek's numbers never stand in."""
    rows = await session.exec(
        select(Player, PlayerGameweekSnapshot, Team.short_name)
        .join(PlayerGameweekSnapshot, col(PlayerGameweekSnapshot.player_id) == Player.id)
        .join(Team, col(Team.id) == Player.team_id)
        .where(PlayerGameweekSnapshot.gameweek == gameweek)
    )
    return [
        PlayerView(
            element_id=player.id,
            web_name=player.web_name,
            team_id=player.team_id,
            team_short_name=short_name,
            position=player.position,
            removed=player.removed,
            snapshot=snapshot,
        )
        for player, snapshot, short_name in rows
    ]


async def _read_leagues(
    session: AsyncSession, manager_id: int, gameweek: int
) -> list[LeagueContext]:
    """The eligible leagues ingested for `gameweek`, without those that have no usable picks."""
    ingested = select(IngestionRun.target_id).where(
        IngestionRun.kind == RunKind.league,
        IngestionRun.gameweek == gameweek,
        col(IngestionRun.status).in_((RunStatus.complete, RunStatus.partial)),
    )
    leagues = await session.exec(
        select(MiniLeague)
        .where(
            MiniLeague.eligibility == LeagueEligibility.eligible, col(MiniLeague.id).in_(ingested)
        )
        .order_by(col(MiniLeague.id))
    )
    contexts = []
    for league in leagues.all():
        try:
            contexts.append(await _league_context(session, league, manager_id, gameweek))
        except (NoPicksError, MissingPicksError, ValueError) as error:
            logger.warning("no metrics for league %s gameweek %s: %s", league.id, gameweek, error)
    return contexts


def _log_left_out(
    leagues: Sequence[LeagueContext], players: Sequence[PlayerView], gameweek: int
) -> None:
    """Name the league assets the strategies cannot show, so that a dropped threat leaves a trace.

    It is done here because the strategies themselves are pure.
    """
    known = {view.element_id for view in players}
    for league in leagues:
        for asset in league.metrics.assets if league.metrics else []:
            if asset.element_id not in known:
                logger.info(
                    "league %s: element %s is left out, it has no snapshot for gameweek %s",
                    league.league.id,
                    asset.element_id,
                    gameweek,
                )


async def _league_context(
    session: AsyncSession, league: MiniLeague, manager_id: int, gameweek: int
) -> LeagueContext:
    """Raises what `league_metrics` raises."""
    stored = await session.exec(
        select(LeagueEntry).where(
            LeagueEntry.league_id == league.id, LeagueEntry.gameweek == gameweek
        )
    )
    entries = list(stored)
    entry_ids = [entry.manager_id for entry in entries]
    picks = await read_picks(session, gameweek, entry_ids)
    metrics = league_metrics(
        league.id, gameweek, picks, manager_id, entry_ids, computed_at=datetime.now(UTC)
    )
    comparison = None
    if len(entries) > 1:
        try:
            comparison = leader_comparison(picks, standing_rows(entries), manager_id)
        except MissingPicksError as error:  # the rival's: mine are in the metrics
            logger.warning("no comparison in league %s: %s", league.id, error)
    return LeagueContext(league=league, entries=entries, metrics=metrics, comparison=comparison)


async def refresh_strategies(
    session: AsyncSession,
    manager_id: int,
    gameweek: int,
    *,
    thresholds: Thresholds,
    generated_at: datetime,
) -> list[StrategyResult]:
    """Run every strategy for `gameweek` and make its row the newest. The caller commits.

    Unchanged facts keep their row as it is. Facts seen before the newest ones get their old row
    back, dated `generated_at`. A stored explanation is never touched. The rows are in registry
    order, then by league; a strategy that failed has none. Raises what `build_context` raises, with
    nothing written.
    """
    ctx = await build_context(session, manager_id, gameweek, thresholds)
    return [
        await _store(session, manager_id, gameweek, draft, generated_at) for draft in run_all(ctx)
    ]


async def _store(
    session: AsyncSession,
    manager_id: int,
    gameweek: int,
    draft: StrategyResultDraft,
    generated_at: datetime,
) -> StrategyResult:
    newest_first = (
        select(StrategyResult)
        .where(
            StrategyResult.manager_id == manager_id,
            StrategyResult.gameweek == gameweek,
            StrategyResult.strategy_id == draft.strategy_id,
            col(StrategyResult.league_id).is_not_distinct_from(draft.league_id),
        )
        .order_by(col(StrategyResult.generated_at).desc())
        .limit(1)
    )
    newest = (await session.exec(newest_first)).first()
    if newest is not None and newest.facts_hash == draft.facts_hash:
        return newest
    stored = await session.exec(
        insert(StrategyResult)
        .values(
            manager_id=manager_id,
            gameweek=gameweek,
            strategy_id=draft.strategy_id,
            league_id=draft.league_id,
            facts=draft.facts.model_dump(mode="json"),
            verdict=draft.verdict.model_dump(mode="json"),
            facts_hash=draft.facts_hash,
            explanation_status=NarrativeStatus.not_requested,
            generated_at=generated_at,
        )
        .on_conflict_do_update(
            constraint="uq_strategyresult_key", set_={"generated_at": generated_at}
        )
        .returning(StrategyResult),
        execution_options={"populate_existing": True},
    )
    result: StrategyResult = stored.scalars().one()
    return result
