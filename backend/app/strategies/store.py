"""The stored strategy results: a `StrategyResult` row for each distinct set of facts.

The refresh job writes them with `refresh_strategies`, right after `refresh_report`; a request only
reads them. Everything is computed from stored rows: no FPL call and no model call.
"""

import logging
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.freshness import read_ingested_gameweeks
from app.gameweeks import read_stored_chips, rival_squad_from
from app.metrics import (
    MissingPicksError,
    NoPicksError,
    PickRow,
    leader_comparison,
    league_metrics,
)
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Fixture,
    LeagueEligibility,
    LeagueEntry,
    MiniLeague,
    NarrativeStatus,
    Player,
    PlayerGameweekSnapshot,
    StrategyResult,
    Team,
)
from app.report.facts import SquadFacts, build_squad_facts
from app.snapshots import read_picks
from app.strategies import (
    REGISTRY,
    DataNeed,
    LeagueContext,
    PlayerView,
    RivalFreeHits,
    Strategy,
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
    leagues = await _read_leagues(session, squad)
    _log_left_out(leagues, players, gameweek)
    return StrategyContext(
        gameweek=gameweek,
        squad_as_of_gameweek=squad.squad_as_of_gameweek,
        squad_from_gameweek=squad.squad_from_gameweek,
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


async def _read_leagues(session: AsyncSession, squad: SquadFacts) -> list[LeagueContext]:
    """The eligible leagues ingested for the last gameweek, without those with no usable picks."""
    gameweek = squad.squad_as_of_gameweek
    contexts = []
    for league in await read_eligible_leagues(session, gameweek):
        try:
            contexts.append(await _league_context(session, league, squad))
        except (NoPicksError, MissingPicksError, ValueError) as error:
            logger.warning("no metrics for league %s gameweek %s: %s", league.id, gameweek, error)
    return contexts


async def read_eligible_leagues(session: AsyncSession, gameweek: int) -> Sequence[MiniLeague]:
    """The eligible leagues that have been ingested for `gameweek`, by id."""
    newest = await read_ingested_gameweeks(session, up_to=gameweek)
    ingested = [league_id for league_id, ingested_for in newest.items() if ingested_for == gameweek]
    leagues = await session.exec(
        select(MiniLeague)
        .where(
            MiniLeague.eligibility == LeagueEligibility.eligible, col(MiniLeague.id).in_(ingested)
        )
        .order_by(col(MiniLeague.id))
    )
    return leagues.all()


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
    session: AsyncSession, league: MiniLeague, squad: SquadFacts
) -> LeagueContext:
    """The squads everyone in the league holds after the last gameweek, mine and the rivals',
    which after a Free Hit are earlier ones. Raises what `league_metrics` raises.
    """
    manager_id, gameweek = squad.manager_id, squad.squad_as_of_gameweek
    stored = await session.exec(
        select(LeagueEntry).where(
            LeagueEntry.league_id == league.id, LeagueEntry.gameweek == gameweek
        )
    )
    entries = list(stored)
    entry_ids = [entry.manager_id for entry in entries]
    mine = {manager_id} & set(entry_ids)
    theirs, free_hits = await _read_rival_picks(session, gameweek, set(entry_ids) - mine)
    picks = [*theirs, *await read_picks(session, squad.squad_from_gameweek, mine)]
    metrics = league_metrics(
        league.id, gameweek, picks, manager_id, entry_ids, computed_at=datetime.now(UTC)
    )
    comparison = None
    if len(entries) > 1:
        try:
            comparison = leader_comparison(picks, standing_rows(entries), manager_id)
        except MissingPicksError as error:  # the rival's: mine are in the metrics
            logger.warning("no comparison in league %s: %s", league.id, error)
    return LeagueContext(
        league=league,
        entries=entries,
        metrics=metrics,
        comparison=comparison,
        rival_free_hits=free_hits,
    )


async def _read_rival_picks(
    session: AsyncSession, gameweek: int, rivals: Collection[int]
) -> tuple[list[PickRow], RivalFreeHits | None]:
    """The picks of `gameweek`, or after a Free Hit those of the squad given back.

    Where that squad is not stored, the Free Hit squad stays, and the count says so.
    """
    chips = await read_stored_chips(session, rivals, gameweek)
    played = {
        rival: rival_squad_from(theirs, gameweek)
        for rival, theirs in chips.items()
        if theirs.get(gameweek) == ChipName.freehit
    }
    by_gameweek: defaultdict[int, set[int]] = defaultdict(set)
    for rival in rivals:
        by_gameweek[played.get(rival) or gameweek].add(rival)
    picks = [
        pick
        for squad_from, managers in sorted(by_gameweek.items())
        for pick in await read_picks(session, squad_from, managers)
    ]
    if not played:
        return picks, None
    not_stored = sum(squad_from is None for squad_from in played.values())
    return picks, RivalFreeHits(
        chip="freehit",
        gameweek=gameweek,
        earlier_squads=len(played) - not_stored,
        free_hit_squads=not_stored,
    )


async def refresh_strategies(
    session: AsyncSession,
    manager_id: int,
    gameweek: int,
    *,
    thresholds: Thresholds,
    generated_at: datetime,
) -> list[StrategyResult]:
    """Run every strategy for `gameweek` and date its row `generated_at`. The caller commits.

    Facts seen before keep their row, and its explanation is never touched; new facts get a new
    row. Every row this step produced carries `generated_at`, so a row dated earlier than the
    newest ones belongs to a strategy or league that this step could not compute. The rows are in
    registry order, then by league. Raises what `build_context` raises, with nothing written.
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


@dataclass(frozen=True)
class ServedResult:
    """The place of one strategy, or of one league for a strategy that needs a league."""

    strategy: Strategy
    league: MiniLeague | None
    row: StrategyResult | None  # None when the last facts step could not compute it
    computed_before: bool  # an earlier step could; its row is not served


async def read_results(
    session: AsyncSession, manager_id: int, gameweek: int, leagues: Sequence[MiniLeague]
) -> list[ServedResult]:
    """What the last facts step for `gameweek` computed, in registry order, then by league.

    `leagues` are those ingested for the gameweek before. Once there is one, the result that says
    there is none is not served. Empty when there has been no facts step.
    """
    mine = (StrategyResult.manager_id == manager_id, StrategyResult.gameweek == gameweek)
    last_step = select(func.max(StrategyResult.generated_at)).where(*mine).scalar_subquery()
    rows = await session.exec(
        select(StrategyResult).where(*mine, StrategyResult.generated_at == last_step)
    )
    current = {(row.strategy_id, row.league_id): row for row in rows}
    if not current:
        return []
    stored = await session.exec(
        select(StrategyResult.strategy_id, StrategyResult.league_id).where(*mine).distinct()
    )
    ever = set(stored)
    served = []
    for strategy in REGISTRY:
        scopes = leagues if DataNeed.league in strategy.needs and leagues else [None]
        for league in scopes:
            key = (strategy.id, league.id if league else None)
            served.append(ServedResult(strategy, league, current.get(key), key in ever))
    return served
