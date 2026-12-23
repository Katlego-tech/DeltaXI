"""Captaincy: my starters ranked by FPL's expected points, and where my captain sits."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Literal

from pydantic import Field

from app.metrics import LeagueAssetMetric, LeagueMetrics
from app.models import PlayerStatus
from app.numbers import fdr_average
from app.report.facts import PlayerFacts
from app.schemas import PositionName
from app.strategies import (
    DataNeed,
    FactsModel,
    NeedsDataFacts,
    RivalFreeHits,
    StrategyContext,
    StrategyFacts,
    Thresholds,
    Verdict,
    VerdictOutcome,
    expect_facts,
    needs_data_verdict,
)
from app.strategies._common import (
    INELIGIBLE_REASONS,
    NOT_EXPECTED_TO_PLAY,
    STARTERS,
    leagues_with_metrics,
)


class OwnershipTier(StrEnum):
    template = "template"
    differential = "differential"
    other = "other"


class IneligibleReason(StrEnum):
    """In the order they are checked."""

    bench = "bench"
    status_i = "status_i"
    status_s = "status_s"
    status_u = "status_u"
    status_n = "status_n"
    blank = "blank"


class CaptainLeagueEO(FactsModel):
    league_id: int
    league_status: Literal["complete", "partial"]
    ml_own_pct: str
    ml_eo_pct: str


class CaptainOption(FactsModel):
    rank: int
    element_id: int
    web_name: str
    team_short_name: str
    position: PositionName
    squad_slot: int
    ep_next: str | None
    form: str
    g1_fixture_count: int
    g1_avg_fdr: str
    selected_by_percent: str
    ownership_tier: OwnershipTier
    status: PlayerStatus
    chance_of_playing_next_round: int | None
    is_captain: bool
    is_vice_captain: bool
    leagues: list[CaptainLeagueEO]


class CurrentCaptain(FactsModel):
    element_id: int
    web_name: str
    rank: int | None  # null when he is not an option
    eligible: bool
    ineligible_reason: IneligibleReason | None
    ep_next: str | None
    selected_by_percent: str


class CaptaincyLeague(FactsModel):
    """What holds for a league's figures in every option."""

    league_id: int
    rival_free_hits: RivalFreeHits | None


class CaptaincyFacts(StrategyFacts):
    # FPL publishes no overall effective ownership per player, so nothing may call this "EO".
    ownership_basis: Literal["selected_by_percent"]
    options_count: int
    options: list[CaptainOption]
    captain: CurrentCaptain
    # A row from before T058 has none.
    leagues: list[CaptaincyLeague] = Field(default_factory=list[CaptaincyLeague])


class Captaincy:
    id = "captaincy"
    title = "Captaincy"
    needs = frozenset({DataNeed.squad})
    uses_league_if_available = True

    def detect(self, ctx: StrategyContext) -> CaptaincyFacts:
        gameweek = ctx.gameweek
        squad = list(ctx.squad.players.values())
        ranked = sorted(
            (player for player in squad if _ineligible_reason(player, gameweek) is None),
            key=lambda player: _rank_key(player, gameweek),
        )
        leagues = _league_assets(ctx)
        options = [
            _option(rank, player, gameweek, ctx.thresholds, leagues)
            for rank, player in enumerate(ranked, start=1)
        ]
        captain = next(player for player in squad if player.is_captain)
        reason = _ineligible_reason(captain, gameweek)
        return CaptaincyFacts(
            strategy_id=self.id,
            gameweek=gameweek,
            squad_as_of_gameweek=ctx.squad_as_of_gameweek,
            squad_from_gameweek=ctx.squad_from_gameweek,
            ownership_basis="selected_by_percent",
            options_count=len(options),
            options=options,
            captain=CurrentCaptain(
                element_id=captain.element_id,
                web_name=captain.web_name,
                rank=None if reason else ranked.index(captain) + 1,
                eligible=reason is None,
                ineligible_reason=reason,
                ep_next=_ep_text(captain),
                selected_by_percent=str(captain.selected_by_percent),
            ),
            leagues=[
                CaptaincyLeague(league_id=metrics.league_id, rival_free_hits=league.rival_free_hits)
                for league, metrics in leagues_with_metrics(ctx)
            ],
        )

    def verdict(self, facts: StrategyFacts) -> Verdict:
        if isinstance(facts, NeedsDataFacts):
            return needs_data_verdict(self.title, facts)
        captaincy = expect_facts(facts, CaptaincyFacts)
        if not captaincy.options:
            return Verdict(
                strategy_id=self.id,
                outcome=VerdictOutcome.not_applicable,
                summary="No player in your starting XI is available to captain.",
                fact_refs=["/options_count"],
            )
        is_top = captaincy.captain.rank == 1
        return Verdict(
            strategy_id=self.id,
            outcome=VerdictOutcome.on_track if is_top else VerdictOutcome.consider_action,
            summary=_summary(captaincy),
            fact_refs=[
                "/squad_from_gameweek",
                "/options_count",
                "/captain/web_name",
                "/captain/rank",
                "/captain/ep_next",
                "/captain/selected_by_percent",
                "/captain/ineligible_reason",
                "/options/0/web_name",
                "/options/0/ep_next",
                "/options/0/selected_by_percent",
            ],
        )


def _ineligible_reason(player: PlayerFacts, gameweek: int) -> IneligibleReason | None:
    if player.squad_slot > STARTERS:
        return IneligibleReason.bench
    if player.status in NOT_EXPECTED_TO_PLAY:
        return IneligibleReason(f"status_{player.status}")
    if player.fixture_counts[str(gameweek)] == 0:
        return IneligibleReason.blank
    return None


def _fdrs(player: PlayerFacts, gameweek: int) -> list[int]:
    return [fixture.fdr for fixture in player.fixtures if fixture.gameweek == gameweek]


def _rank_key(player: PlayerFacts, gameweek: int) -> tuple[bool, Decimal, Decimal, Fraction, int]:
    """Most expected points first (unknown ones last), then form, then the easier fixtures."""
    fdrs = _fdrs(player, gameweek)
    return (
        player.ep_next is None,
        -(player.ep_next or Decimal(0)),
        -player.form,
        Fraction(sum(fdrs), len(fdrs)),
        player.element_id,
    )


def _ep_text(player: PlayerFacts) -> str | None:
    return None if player.ep_next is None else str(player.ep_next)


def _league_assets(
    ctx: StrategyContext,
) -> list[tuple[LeagueMetrics, Mapping[int, LeagueAssetMetric]]]:
    """Each league that has metrics, by id, with its assets by element."""
    return [
        (metrics, {asset.element_id: asset for asset in metrics.assets})
        for _, metrics in leagues_with_metrics(ctx)
    ]


def _option(
    rank: int,
    player: PlayerFacts,
    gameweek: int,
    thresholds: Thresholds,
    leagues: Sequence[tuple[LeagueMetrics, Mapping[int, LeagueAssetMetric]]],
) -> CaptainOption:
    fdrs = _fdrs(player, gameweek)
    return CaptainOption(
        rank=rank,
        element_id=player.element_id,
        web_name=player.web_name,
        team_short_name=player.team_short_name,
        position=player.position,
        squad_slot=player.squad_slot,
        ep_next=_ep_text(player),
        form=str(player.form),
        g1_fixture_count=len(fdrs),
        g1_avg_fdr=str(fdr_average(fdrs)),
        selected_by_percent=str(player.selected_by_percent),
        ownership_tier=_tier(player.selected_by_percent, thresholds),
        status=player.status,
        chance_of_playing_next_round=player.chance_of_playing_next_round,
        is_captain=player.is_captain,
        is_vice_captain=player.is_vice_captain,
        leagues=[
            CaptainLeagueEO(
                league_id=league.league_id,
                league_status=league.status,
                ml_own_pct=str(assets[player.element_id].ml_own_pct),
                ml_eo_pct=str(assets[player.element_id].ml_eo_pct),
            )
            for league, assets in leagues
            if player.element_id in assets
        ],
    )


def _tier(ownership: Decimal, thresholds: Thresholds) -> OwnershipTier:
    if ownership >= thresholds.template_ownership_pct:
        return OwnershipTier.template
    if ownership <= thresholds.differential_ownership_pct:
        return OwnershipTier.differential
    return OwnershipTier.other


def _summary(facts: CaptaincyFacts) -> str:
    captain, top = facts.captain, facts.options[0]
    subject = f"Your GW{facts.squad_from_gameweek} captain {captain.web_name}"
    numbers = _numbers(captain)
    if captain.rank == 1:
        return f"{subject} is the top-ranked option ({numbers})."
    top_option = f"Top option: {top.web_name} ({_numbers(top)})."
    if captain.ineligible_reason is not None:
        reason = INELIGIBLE_REASONS[captain.ineligible_reason].format(gameweek=facts.gameweek)
        return f"{subject} is not a captain option ({reason}). {top_option}"
    return (
        f"{subject} ranks {captain.rank} of {facts.options_count} options ({numbers}). {top_option}"
    )


def _numbers(player: CurrentCaptain | CaptainOption) -> str:
    return f"{player.ep_next or 'no'} expected points, selected by {player.selected_by_percent}%"
