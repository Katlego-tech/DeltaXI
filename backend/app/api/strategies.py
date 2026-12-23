"""GET /strategies and /strategies/{id}: every strategy applied to my squad, and one explained."""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.leagues import no_league_data, read_analysed_league
from app.api.me import read_leagues_summary
from app.api.report import LastSquad, not_ready, read_last_squad
from app.db import open_session
from app.errors import ApiError
from app.freshness import (
    RunHistory,
    UpstreamDownDep,
    compute_stale,
    partial_league,
    read_entry_history,
    read_league_history,
    status_of,
)
from app.models import MiniLeague, Report
from app.narrative.report_summary import stored_facts
from app.narrative.strategy_explainer import explanation_block
from app.report.facts import SquadFacts
from app.schemas import (
    Envelope,
    LeagueRef,
    LeaguesSummary,
    PartialInfo,
    PartialLeague,
    StaleInfo,
    Status,
    StrategyNarrative,
    UtcDateTime,
)
from app.snapshots import compute_metrics, read_report, read_snapshot
from app.strategies import REGISTRY, DataNeed, NeedsDataFacts, Verdict, get_strategy
from app.strategies.captaincy import CaptaincyFacts
from app.strategies.chips import ChipsFacts
from app.strategies.differentials import DifferentialsFacts
from app.strategies.fixture_swings import FixtureSwingsFacts
from app.strategies.minileague import MiniLeagueFacts
from app.strategies.store import ServedResult, read_eligible_leagues, read_results
from app.strategies.template import TemplateFacts

router = APIRouter()

PATH = "/strategies"


class StrategyListItem(BaseModel):
    strategy_id: str
    title: str
    league_id: int | None
    league_name: str | None
    href: str
    available: bool
    unavailable_reason: str | None
    status: Status
    partial: PartialInfo | None
    verdict: Verdict | None
    facts_hash: str | None
    generated_at: UtcDateTime | None


class StrategyListResponse(Envelope):
    generated_at: UtcDateTime
    squad_as_of_gameweek: int
    squad_from_gameweek: int
    leagues: LeaguesSummary
    strategies: list[StrategyListItem]


class StrategyDetailResponse(Envelope):
    generated_at: UtcDateTime
    squad_as_of_gameweek: int
    squad_from_gameweek: int
    strategy_id: str
    title: str
    league: LeagueRef | None
    facts_hash: str
    squad_facts_hash: str
    # No two of these have the same fields, so the stored facts fit exactly one.
    facts: (
        TemplateFacts
        | DifferentialsFacts
        | FixtureSwingsFacts
        | CaptaincyFacts
        | ChipsFacts
        | MiniLeagueFacts
        | NeedsDataFacts
    )
    verdict: Verdict
    narrative: StrategyNarrative
    squad_facts: SquadFacts
    leagues: LeaguesSummary | None  # only for a strategy that needs a league


def _leagues_read(facts: Any) -> Iterator[tuple[int, bool]]:
    """Each league some facts were computed from, and whether it was partial then."""
    if isinstance(facts, dict):
        if "league_status" in facts:
            yield facts["league_id"], facts["league_status"] == "partial"
        for value in facts.values():
            yield from _leagues_read(value)
    elif isinstance(facts, list):
        for item in facts:
            yield from _leagues_read(item)


@dataclass
class _Freshness:
    """How current results are. What several of them share is read once."""

    session: AsyncSession
    redis: Redis
    squad: LastSquad
    squad_runs: list[RunHistory]
    bootstrap_fetched_at: datetime
    upstream_down: bool
    now: datetime
    league_runs: dict[int, RunHistory] = field(default_factory=dict)
    partial_leagues: dict[int, PartialLeague] = field(default_factory=dict)

    async def of(
        self, results: Iterable[ServedResult]
    ) -> tuple[Status, PartialInfo | None, StaleInfo | None]:
        """The status, partial and stale fields of a payload made of `results`."""
        league_ids, partial_ids = set[int](), set[int]()
        for result in results:
            if result.league:
                league_ids.add(result.league.id)
            for league_id, partial in _leagues_read(result.row.facts if result.row else None):
                league_ids.add(league_id)
                if partial:
                    partial_ids.add(league_id)
        stale = compute_stale(
            [*self.squad_runs, *[await self._runs_of(id_) for id_ in sorted(league_ids)]],
            upstream_down=self.upstream_down,
            now=self.now,
            check_refresh=True,
            awaited_since=self.squad.awaited_since,
            bootstrap_fetched_at=self.bootstrap_fetched_at,
        )
        leagues = [await self._partial(id_) for id_ in sorted(partial_ids)]
        partial_info = PartialInfo(leagues=leagues) if leagues else None
        return status_of(stale, partial_info), partial_info, stale

    async def _runs_of(self, league_id: int) -> RunHistory:
        if league_id not in self.league_runs:
            self.league_runs[league_id] = await read_league_history(
                self.session, league_id, self.squad.gameweek
            )
        return self.league_runs[league_id]

    async def _partial(self, league_id: int) -> PartialLeague:
        if league_id not in self.partial_leagues:
            gameweek = self.squad.gameweek
            metrics = await read_snapshot(self.redis, league_id, gameweek)
            if metrics is None:
                metrics = await compute_metrics(self.session, league_id, gameweek, self.now)
            self.partial_leagues[league_id] = partial_league(metrics)
        return self.partial_leagues[league_id]


@dataclass(frozen=True)
class _Board:
    """The last facts step: its results, and the squad facts stored with them."""

    report: Report
    squad_facts: SquadFacts
    results: list[ServedResult]
    freshness: _Freshness


async def _read_board(
    session: AsyncSession,
    request: Request,
    squad: LastSquad,
    leagues: Sequence[MiniLeague],
    now: datetime,
    *,
    upstream_down: bool,
) -> _Board:
    results = await read_results(session, squad.manager_id, squad.next_gameweek, leagues)
    report = await read_report(session, squad.manager_id, squad.next_gameweek)
    facts = stored_facts(report) if report else None
    if not results or report is None or facts is None:
        raise await squad.not_built(session, f"strategy results for gameweek {squad.next_gameweek}")
    entry = await read_entry_history(session, squad.manager_id, squad.gameweek)
    freshness = _Freshness(
        session=session,
        redis=request.app.state.redis,
        squad=squad,
        squad_runs=[squad.reference, entry],
        bootstrap_fetched_at=facts.source.bootstrap_fetched_at,
        upstream_down=upstream_down,
        now=now,
    )
    return _Board(report, facts, results, freshness)


def _why_unavailable(result: ServedResult, gameweek: int) -> str:
    strategy_id = result.strategy.id
    if result.computed_before:
        return (
            f"strategy {strategy_id} could not be computed from the current data "
            f"for gameweek {gameweek}"
        )
    return f"no result stored for strategy {strategy_id} for gameweek {gameweek}"


async def _list_item(result: ServedResult, board: _Board, gameweek: int) -> StrategyListItem:
    status, partial, _ = await board.freshness.of([result])
    row, league = result.row, result.league
    query = f"?league_id={league.id}" if league else ""
    return StrategyListItem(
        strategy_id=result.strategy.id,
        title=result.strategy.title,
        league_id=league.id if league else None,
        league_name=league.name if league else None,
        href=f"/api/v1{PATH}/{result.strategy.id}{query}",
        available=row is not None,
        unavailable_reason=None if row else _why_unavailable(result, gameweek),
        status=status,
        partial=partial,
        verdict=Verdict.model_validate(row.verdict) if row else None,
        facts_hash=row.facts_hash if row else None,
        generated_at=row.generated_at if row else None,
    )


@router.get(PATH)
async def list_strategies(request: Request, upstream_down: UpstreamDownDep) -> StrategyListResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    size_cap: int = request.app.state.settings.league_size_cap
    async with open_session(request.app.state.engine) as session:
        squad = await read_last_squad(session, now)
        leagues = await read_eligible_leagues(session, squad.gameweek)
        board = await _read_board(
            session, request, squad, leagues, now, upstream_down=upstream_down
        )
        items = [await _list_item(row, board, squad.next_gameweek) for row in board.results]
        status, partial, stale = await board.freshness.of(board.results)
        built = [item.generated_at for item in items if item.generated_at]
        return StrategyListResponse(
            gameweek=squad.next_gameweek,
            generated_at=min(built, default=board.report.generated_at),
            status=status,
            partial=partial,
            stale=stale,
            squad_as_of_gameweek=squad.gameweek,
            squad_from_gameweek=board.squad_facts.squad_from_gameweek,
            leagues=await read_leagues_summary(session, squad.gameweek, size_cap),
            strategies=items,
        )


def _bad_league_id(message: str) -> ApiError:
    problem = {"param": "league_id", "location": "query", "message": message}
    return ApiError("validation_error", 422, f"league_id: {message}", {"errors": [problem]})


async def _requested_league(
    session: AsyncSession,
    league_id: int | None,
    ingested: Sequence[MiniLeague],
    squad: LastSquad,
    size_cap: int,
) -> LeagueRef | None:
    """The league to serve; None when no league is asked for and none has been ingested."""
    if league_id is None:
        if ingested:
            raise _bad_league_id("this strategy is applied to one league, so say which")
        return None
    league = await read_analysed_league(session, league_id, size_cap)
    if league_id not in {row.id for row in ingested}:
        raise no_league_data(league_id, squad.gameweek)
    return league


def _result_of(board: _Board, strategy_id: str, league_id: int | None) -> ServedResult:
    for result in board.results:
        if (result.strategy.id, result.league.id if result.league else None) == (
            strategy_id,
            league_id,
        ):
            return result
    raise LookupError(f"no place for strategy {strategy_id}, league {league_id}")


def _not_computed(result: ServedResult, gameweek: int) -> ApiError:
    league = f" for league {result.league.id}" if result.league else ""
    what = f"result of strategy {result.strategy.id}{league} for gameweek {gameweek}"
    return not_ready(what, _why_unavailable(result, gameweek))


@router.get(PATH + "/{id}")
async def get_strategy_detail(
    request: Request,
    response: Response,
    upstream_down: UpstreamDownDep,
    strategy_id: Annotated[str, Path(alias="id")],
    league_id: Annotated[int | None, Query(ge=1)] = None,
    narrative: Literal["true", "false"] = "true",
) -> StrategyDetailResponse:
    known = [strategy.id for strategy in REGISTRY]
    if strategy_id not in known:
        details = {"strategy_id": strategy_id, "known": known}
        raise ApiError("strategy_not_found", 404, f"there is no strategy {strategy_id}", details)
    strategy = get_strategy(strategy_id)
    needs_league = DataNeed.league in strategy.needs
    if league_id is not None and not needs_league:
        raise _bad_league_id(f"strategy {strategy_id} is not applied to one league")

    now = datetime.now(UTC).replace(microsecond=0)
    state = request.app.state
    size_cap: int = state.settings.league_size_cap
    async with open_session(state.engine) as session:
        squad = await read_last_squad(session, now)
        gameweek = squad.next_gameweek
        ingested = await read_eligible_leagues(session, squad.gameweek)
        league = None
        if needs_league:
            league = await _requested_league(session, league_id, ingested, squad, size_cap)
        board = await _read_board(
            session, request, squad, ingested, now, upstream_down=upstream_down
        )
        result = _result_of(board, strategy_id, league_id)
        row = result.row
        if row is None:
            raise _not_computed(result, gameweek)
        status, partial, stale = await board.freshness.of([result])
        summary = None
        if needs_league:
            summary = await read_leagues_summary(session, squad.gameweek, size_cap)
        block = await explanation_block(
            session, row, board.squad_facts, state.narrator, request=narrative == "true"
        )
        if block.poll_after_seconds is not None:
            response.headers["Retry-After"] = str(block.poll_after_seconds)
        return StrategyDetailResponse.model_validate(
            {
                "gameweek": gameweek,
                "generated_at": row.generated_at,
                "status": status,
                "partial": partial,
                "stale": stale,
                "squad_as_of_gameweek": squad.gameweek,
                "squad_from_gameweek": board.squad_facts.squad_from_gameweek,
                "strategy_id": strategy_id,
                "title": strategy.title,
                "league": league,
                "facts_hash": row.facts_hash,
                "squad_facts_hash": board.report.facts_hash,
                "facts": row.facts,
                "verdict": row.verdict,
                "narrative": block,
                "squad_facts": board.squad_facts,
                "leagues": summary,
            }
        )
