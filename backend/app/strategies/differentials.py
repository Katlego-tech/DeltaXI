"""Differentials: the players in my squad that few managers own."""

from collections.abc import Iterator
from decimal import Decimal
from enum import StrEnum

from app.models import PlayerStatus
from app.report.facts import FixtureFact, PlayerFacts
from app.schemas import PositionName
from app.strategies import (
    DataNeed,
    FactsModel,
    NeedsDataFacts,
    StrategyContext,
    StrategyFacts,
    Verdict,
    VerdictOutcome,
    expect_facts,
    needs_data_verdict,
)
from app.strategies._common import NEXT_WINDOW, NOT_EXPECTED_TO_PLAY, name_list, threshold_text


class DifferentialFlag(StrEnum):
    """In the order a player's flags are listed."""

    not_expected_to_play = "not_expected_to_play"
    tough_run = "tough_run"


class DifferentialPlayer(FactsModel):
    element_id: int
    web_name: str
    team_short_name: str
    position: PositionName
    squad_slot: int
    selected_by_percent: str
    form: str
    ep_next: str | None
    status: PlayerStatus
    fixtures: list[FixtureFact]
    next3_avg_fdr: str | None
    next5_avg_fdr: str | None
    flags: list[DifferentialFlag]


class DifferentialsFacts(StrategyFacts):
    threshold: str
    tough_run_threshold: str
    count: int
    next_window_gameweeks: int
    players: list[DifferentialPlayer]


class Differentials:
    id = "differentials"
    title = "Differentials"
    needs = frozenset({DataNeed.squad})
    uses_league_if_available = False

    def detect(self, ctx: StrategyContext) -> DifferentialsFacts:
        threshold = ctx.thresholds.differential_ownership_pct
        tough_run = ctx.thresholds.tough_run_fdr
        players = sorted(
            (p for p in ctx.squad.players.values() if p.selected_by_percent <= threshold),
            key=lambda player: (player.selected_by_percent, player.element_id),
        )
        return DifferentialsFacts(
            strategy_id=self.id,
            gameweek=ctx.gameweek,
            squad_as_of_gameweek=ctx.squad_as_of_gameweek,
            squad_from_gameweek=ctx.squad_from_gameweek,
            threshold=threshold_text(threshold),
            tough_run_threshold=threshold_text(tough_run),
            count=len(players),
            next_window_gameweeks=NEXT_WINDOW,
            players=[_differential(player, tough_run) for player in players],
        )

    def verdict(self, facts: StrategyFacts) -> Verdict:
        if isinstance(facts, NeedsDataFacts):
            return needs_data_verdict(self.title, facts)
        owned = expect_facts(facts, DifferentialsFacts)
        flagged = any(player.flags for player in owned.players)
        return Verdict(
            strategy_id=self.id,
            outcome=VerdictOutcome.consider_action if flagged else VerdictOutcome.on_track,
            summary=_summary(owned),
            fact_refs=list(_fact_refs(owned)),
        )


def _differential(player: PlayerFacts, tough_run_fdr: Decimal) -> DifferentialPlayer:
    return DifferentialPlayer(
        element_id=player.element_id,
        web_name=player.web_name,
        team_short_name=player.team_short_name,
        position=player.position,
        squad_slot=player.squad_slot,
        selected_by_percent=str(player.selected_by_percent),
        form=str(player.form),
        ep_next=None if player.ep_next is None else str(player.ep_next),
        status=player.status,
        fixtures=player.fixtures,
        next3_avg_fdr=player.next3_avg_fdr,
        next5_avg_fdr=player.next5_avg_fdr,
        flags=list(_flags(player, tough_run_fdr)),
    )


def _flags(player: PlayerFacts, tough_run_fdr: Decimal) -> Iterator[DifferentialFlag]:
    if player.status in NOT_EXPECTED_TO_PLAY:
        yield DifferentialFlag.not_expected_to_play
    if player.next3_avg_fdr is not None and Decimal(player.next3_avg_fdr) >= tough_run_fdr:
        yield DifferentialFlag.tough_run


def _summary(facts: DifferentialsFacts) -> str:
    text = (
        f"Differentials you own (owned by at most {facts.threshold}% of all managers): "
        f"{facts.count}."
    )
    if facts.players:
        window = f"next-{facts.next_window_gameweeks} average FDR"
        rows = "; ".join(
            f"{p.web_name} ({p.selected_by_percent}%, form {p.form}, "
            f"{window} {p.next5_avg_fdr or 'no fixtures'})"
            for p in facts.players
        )
        text += f" {rows}."
    flagged = "; ".join(
        f"{p.web_name} ({name_list(flag.replace('_', ' ') for flag in p.flags)})"
        for p in facts.players
        if p.flags
    )
    return f"{text} Flagged: {flagged}." if flagged else text


def _fact_refs(facts: DifferentialsFacts) -> Iterator[str]:
    yield from ("/threshold", "/count", "/next_window_gameweeks")
    for index in range(len(facts.players)):
        for field in ("web_name", "selected_by_percent", "form", "next5_avg_fdr"):
            yield f"/players/{index}/{field}"
    for index, player in enumerate(facts.players):
        if player.flags:
            yield f"/players/{index}/flags"
