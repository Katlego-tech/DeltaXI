"""The strategy library: rules that turn stored data into facts and a verdict.

Each strategy is a pure function of a `StrategyContext`: no I/O, no clock and no model call. Every
number in a verdict is a field of that strategy's facts.
"""

import hashlib
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, fields, replace
from decimal import Decimal
from enum import StrEnum
from typing import Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict

from app.config import Settings
from app.metrics import LeaderComparison, LeagueMetrics
from app.models import (
    ChipPlay,
    ChipWindow,
    Fixture,
    LeagueEntry,
    MiniLeague,
    PlayerGameweekSnapshot,
    Position,
    Team,
)
from app.report.facts import SquadFacts

logger = logging.getLogger(__name__)


class DataNeed(StrEnum):
    squad = "squad"
    league = "league"


class VerdictOutcome(StrEnum):
    on_track = "on_track"
    consider_action = "consider_action"
    not_applicable = "not_applicable"
    needs_league_data = "needs_league_data"


# --- What a strategy reads ---


@dataclass(frozen=True)
class Thresholds:
    """The settings that decide verdicts. A test passes other values instead of the environment."""

    template_ownership_pct: Decimal
    differential_ownership_pct: Decimal
    tough_run_fdr: Decimal
    fixture_swing_fdr: Decimal
    minileague_chase_pts_per_gw: Decimal

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        return cls(**{field.name: getattr(settings, field.name) for field in fields(cls)})


@dataclass(frozen=True)
class PlayerView:
    element_id: int
    web_name: str
    team_id: int
    team_short_name: str
    position: Position
    removed: bool
    snapshot: PlayerGameweekSnapshot  # the row for the context's gameweek


@dataclass(frozen=True)
class LeagueContext:
    league: MiniLeague
    entries: list[LeagueEntry]
    metrics: LeagueMetrics | None = None
    comparison: LeaderComparison | None = None
    rival_free_hits: RivalFreeHits | None = None


@dataclass(frozen=True)
class StrategyContext:
    gameweek: int  # the one the advice is for
    squad_as_of_gameweek: int  # the one before it
    squad_from_gameweek: int  # the one my squad is from: an earlier one after a Free Hit
    squad: SquadFacts
    players: list[PlayerView]  # every player, not only the squad
    teams: list[Team]
    fixtures: list[Fixture]  # the whole season
    chip_windows: list[ChipWindow]
    chip_plays: list[ChipPlay]  # the manager's own
    leagues: list[LeagueContext]  # eligible and ingested; may be empty
    league: LeagueContext | None  # set only when scoped to one league
    thresholds: Thresholds

    def scoped(self, league: LeagueContext) -> StrategyContext:
        return replace(self, league=league)


# --- What a strategy returns ---


class FactsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StrategyFacts(FactsModel):
    strategy_id: str
    gameweek: int
    squad_as_of_gameweek: int
    squad_from_gameweek: int


class NeedsDataFacts(StrategyFacts):
    """Stands in for a strategy's facts when the data it needs has not been ingested."""

    missing: list[DataNeed]


class RivalFreeHits(FactsModel):
    """The rivals of one league who played Free Hit in the last gameweek, by the squad counted."""

    chip: Literal["freehit"]  # what a sentence that says "Free Hit" cites
    gameweek: int
    earlier_squads: int  # the one FPL has given back
    free_hit_squads: int  # the Free Hit squad itself: the earlier one is not stored


class Verdict(BaseModel, frozen=True):
    strategy_id: str
    outcome: VerdictOutcome
    summary: str
    fact_refs: list[str]  # JSON Pointers into this strategy's facts


class Strategy(Protocol):
    id: str
    title: str
    needs: frozenset[DataNeed]
    uses_league_if_available: bool

    def detect(self, ctx: StrategyContext) -> StrategyFacts: ...

    def verdict(self, facts: StrategyFacts) -> Verdict: ...


@dataclass(frozen=True)
class StrategyResultDraft:
    strategy_id: str
    league_id: int | None
    facts: StrategyFacts
    verdict: Verdict
    facts_hash: str


def facts_hash(facts: StrategyFacts, verdict: Verdict) -> str:
    """sha256 of the canonical JSON of the facts and the verdict."""
    payload = {"facts": facts.model_dump(mode="json"), "verdict": verdict.model_dump(mode="json")}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def needs_data_verdict(title: str, facts: NeedsDataFacts) -> Verdict:
    return Verdict(
        strategy_id=facts.strategy_id,
        outcome=VerdictOutcome.needs_league_data,
        summary=f"{title} needs league data: none of your private leagues has been analysed yet.",
        fact_refs=[f"/missing/{index}" for index in range(len(facts.missing))],
    )


def expect_facts[Facts: StrategyFacts](facts: StrategyFacts, kind: type[Facts]) -> Facts:
    """The facts as the strategy's own class. Another strategy's facts are a caller's mistake."""
    if not isinstance(facts, kind):
        raise TypeError(f"expected {kind.__name__}, not {type(facts).__name__}")
    return facts


# --- The registry ---

# The strategies import the types above, so they can only be imported once those exist.
from app.strategies.captaincy import Captaincy  # noqa: E402
from app.strategies.chips import Chips  # noqa: E402
from app.strategies.differentials import Differentials  # noqa: E402
from app.strategies.fixture_swings import FixtureSwings  # noqa: E402
from app.strategies.minileague import MiniLeagueTactics  # noqa: E402
from app.strategies.template import Template  # noqa: E402

REGISTRY: tuple[Strategy, ...] = (
    Template(),
    Differentials(),
    FixtureSwings(),
    Captaincy(),
    Chips(),
    MiniLeagueTactics(),
)


def get_strategy(strategy_id: str) -> Strategy:
    """Raises `KeyError` on an unknown id."""
    return {strategy.id: strategy for strategy in REGISTRY}[strategy_id]


def run_all(ctx: StrategyContext) -> list[StrategyResultDraft]:
    """Every strategy's result, in registry order. One that raises is logged and left out."""
    drafts = []
    for strategy in REGISTRY:
        for scope in _scopes(strategy, ctx):
            try:
                drafts.append(_run(strategy, scope))
            except Exception:
                logger.exception("strategy %s failed", strategy.id)
    return drafts


def _scopes(strategy: Strategy, ctx: StrategyContext) -> Iterator[StrategyContext]:
    """The context once or, for a strategy that needs a league, once per league."""
    if DataNeed.league not in strategy.needs or not ctx.leagues:
        yield ctx
        return
    for league in sorted(ctx.leagues, key=lambda league: league.league.id):
        yield ctx.scoped(league)


def _run(strategy: Strategy, ctx: StrategyContext) -> StrategyResultDraft:
    facts: StrategyFacts
    if DataNeed.league in strategy.needs and ctx.league is None:
        facts = NeedsDataFacts(
            strategy_id=strategy.id,
            gameweek=ctx.gameweek,
            squad_as_of_gameweek=ctx.squad_as_of_gameweek,
            squad_from_gameweek=ctx.squad_from_gameweek,
            missing=[DataNeed.league],
        )
    else:
        facts = strategy.detect(ctx)
    verdict = strategy.verdict(facts)
    return StrategyResultDraft(
        strategy_id=strategy.id,
        league_id=None if ctx.league is None else ctx.league.league.id,
        facts=facts,
        verdict=verdict,
        facts_hash=facts_hash(facts, verdict),
    )
