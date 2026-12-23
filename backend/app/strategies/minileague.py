"""Mini-league tactics: whether the gap to a league's leader calls for cover or for risk."""

from collections.abc import Iterator
from decimal import Decimal
from typing import Literal

from app.metrics import pick_comparison_target
from app.numbers import round_half_up_2dp
from app.report.facts import LAST_GAMEWEEK
from app.strategies import (
    DataNeed,
    FactsModel,
    NeedsDataFacts,
    RivalFreeHits,
    StrategyContext,
    StrategyFacts,
    Verdict,
    VerdictOutcome,
    expect_facts,
    needs_data_verdict,
)
from app.strategies._common import (
    name_list,
    rival_free_hits_refs,
    rival_free_hits_text,
    standing_rows,
    threshold_text,
)

MINILEAGUE_CITED_ROWS = 3  # the league screens show the full tables


class ThreatRow(FactsModel):
    element_id: int
    web_name: str
    ml_own_pct: str
    ml_eo_pct: str
    net_exposure_pp: str
    my_multiplier: int


class DiffRow(FactsModel):
    element_id: int
    web_name: str
    my_multiplier: int
    rival_multiplier: int


class MiniLeagueFacts(StrategyFacts):
    league_id: int
    league_status: Literal["complete", "partial"] | None  # these three are null without metrics
    n_entries: int | None
    expected_entries: int | None
    my_manager_id: int
    my_rank: int
    my_total: int
    leader_manager_id: int
    leader_total: int
    i_am_leader: bool
    gap: int
    lead_over_second: int | None  # null unless I lead somebody
    gameweeks_remaining: int
    points_per_gw_needed: str
    chase_threshold: str
    compared_against: Literal["leader", "second"] | None  # null when I am the only entry
    rank_threats: list[ThreatRow]
    differentials_vs_leader: list[DiffRow]
    rival_free_hits: RivalFreeHits | None = None  # a row from before T058 has none


class MiniLeagueTactics:
    id = "minileague"
    title = "Mini-league tactics"
    needs = frozenset({DataNeed.squad, DataNeed.league})
    uses_league_if_available = True

    def detect(self, ctx: StrategyContext) -> MiniLeagueFacts:
        """The facts of `ctx.league`. Raises `ValueError` when its standings do not list me."""
        league = ctx.league
        if league is None:
            raise ValueError("the context is not scoped to a league")
        me = ctx.squad.manager_id
        entries = {entry.manager_id: entry for entry in league.entries}
        rival, compared_against = None, None
        if entries.keys() != {me}:
            rival_id, compared_against = pick_comparison_target(standing_rows(league.entries), me)
            rival = entries[rival_id]
        i_am_leader = compared_against != "leader"
        mine = entries[me]
        leader = mine if rival is None or i_am_leader else rival
        gap = leader.total - mine.total
        gameweeks_remaining = LAST_GAMEWEEK - ctx.squad_as_of_gameweek
        metrics, comparison = league.metrics, league.comparison
        # An element without a player view is left out: it has no name to show.
        names = {view.element_id: view.web_name for view in ctx.players}
        threats = [row for row in metrics.rank_threat if row.element_id in names] if metrics else []
        differentials = (
            [row for row in comparison.rows if row.element_id in names] if comparison else []
        )
        return MiniLeagueFacts(
            strategy_id=self.id,
            gameweek=ctx.gameweek,
            squad_as_of_gameweek=ctx.squad_as_of_gameweek,
            squad_from_gameweek=ctx.squad_from_gameweek,
            league_id=league.league.id,
            league_status=metrics.status if metrics else None,
            n_entries=metrics.n_entries if metrics else None,
            expected_entries=metrics.expected_entries if metrics else None,
            my_manager_id=me,
            my_rank=mine.rank,
            my_total=mine.total,
            leader_manager_id=leader.manager_id,
            leader_total=leader.total,
            i_am_leader=i_am_leader,
            gap=gap,
            lead_over_second=mine.total - rival.total if rival and i_am_leader else None,
            gameweeks_remaining=gameweeks_remaining,
            points_per_gw_needed=str(round_half_up_2dp(gap, gameweeks_remaining)),
            chase_threshold=threshold_text(ctx.thresholds.minileague_chase_pts_per_gw),
            compared_against=compared_against,
            rank_threats=[
                ThreatRow(
                    element_id=row.element_id,
                    web_name=names[row.element_id],
                    ml_own_pct=str(row.ml_own_pct),
                    ml_eo_pct=str(row.ml_eo_pct),
                    net_exposure_pp=str(row.net_exposure_pp),
                    my_multiplier=row.my_multiplier,
                )
                for row in threats[:MINILEAGUE_CITED_ROWS]
            ],
            differentials_vs_leader=[
                DiffRow(
                    element_id=row.element_id,
                    web_name=names[row.element_id],
                    my_multiplier=row.my_multiplier,
                    rival_multiplier=row.rival_multiplier,
                )
                for row in differentials[:MINILEAGUE_CITED_ROWS]
            ],
            rival_free_hits=league.rival_free_hits,
        )

    def verdict(self, facts: StrategyFacts) -> Verdict:
        if isinstance(facts, NeedsDataFacts):
            return needs_data_verdict(self.title, facts)
        league = expect_facts(facts, MiniLeagueFacts)
        chasing = not league.i_am_leader and (
            Decimal(league.points_per_gw_needed) >= Decimal(league.chase_threshold)
        )
        return Verdict(
            strategy_id=self.id,
            outcome=VerdictOutcome.consider_action if chasing else VerdictOutcome.on_track,
            summary="".join(_summary(league, chasing=chasing)),
            fact_refs=list(_fact_refs(league, chasing=chasing)),
        )


def _summary(facts: MiniLeagueFacts, *, chasing: bool) -> Iterator[str]:
    weeks = f"with {facts.gameweeks_remaining} gameweeks left"
    if facts.i_am_leader:
        lead = facts.lead_over_second
        by = "" if lead is None else f" by {lead} points"
        yield f"You lead league {facts.league_id}{by} {weeks}: cover rival threats."
    else:
        side, advice = (
            ("at or above", "take differential risk")
            if chasing
            else ("below", "cover rival threats")
        )
        yield (
            f"You are {facts.gap} points behind the leader of league {facts.league_id} {weeks}, "
            f"so you need {facts.points_per_gw_needed} points per gameweek, "
            f"{side} the {facts.chase_threshold} chase threshold: {advice}."
        )
    if chasing and facts.differentials_vs_leader:  # only somebody behind the leader chases
        names = name_list(
            f"{row.web_name} (you {row.my_multiplier}, rival {row.rival_multiplier})"
            for row in facts.differentials_vs_leader
        )
        yield f" Differentials against the leader: {names}."
    if not chasing and facts.rank_threats:
        names = name_list(
            f"{row.web_name} (net exposure {row.net_exposure_pp})" for row in facts.rank_threats
        )
        yield f" Biggest rank threats: {names}."
    if facts.league_status == "partial":
        yield f" Computed over {facts.n_entries} of {facts.expected_entries} entries (partial)."
    yield rival_free_hits_text(facts.rival_free_hits)


def _fact_refs(facts: MiniLeagueFacts, *, chasing: bool) -> Iterator[str]:
    yield from (
        "/league_id",
        "/gap",
        "/gameweeks_remaining",
        "/points_per_gw_needed",
        "/chase_threshold",
        "/lead_over_second",
    )
    if chasing:
        for index in range(len(facts.differentials_vs_leader)):
            yield f"/differentials_vs_leader/{index}/web_name"
            yield f"/differentials_vs_leader/{index}/my_multiplier"
            yield f"/differentials_vs_leader/{index}/rival_multiplier"
    else:
        for index in range(len(facts.rank_threats)):
            yield f"/rank_threats/{index}/web_name"
            yield f"/rank_threats/{index}/net_exposure_pp"
    if facts.league_status == "partial":
        yield from ("/n_entries", "/expected_entries")
    yield from rival_free_hits_refs(facts.rival_free_hits)
