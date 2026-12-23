"""Template players: the ones a large share of managers own, and which of them I lack."""

from collections.abc import Iterator, Mapping
from decimal import Decimal
from typing import Literal

from app.metrics import LeagueMetrics
from app.models import PlayerStatus
from app.schemas import PositionName
from app.strategies import (
    DataNeed,
    FactsModel,
    LeagueContext,
    NeedsDataFacts,
    PlayerView,
    RivalFreeHits,
    StrategyContext,
    StrategyFacts,
    Verdict,
    VerdictOutcome,
    expect_facts,
    needs_data_verdict,
)
from app.strategies._common import (
    leagues_with_metrics,
    name_list,
    rival_free_hits_refs,
    rival_free_hits_text,
    threshold_text,
)

# Left the club or not in its squad list. Injured, suspended and doubtful players stay template.
CANNOT_BE_BOUGHT = frozenset({PlayerStatus.u, PlayerStatus.n})


class TemplatePlayer(FactsModel):
    element_id: int
    web_name: str
    team_short_name: str
    position: PositionName
    selected_by_percent: str
    status: PlayerStatus
    squad_slot: int | None  # null when I lack him


class TemplateLeaguePlayer(FactsModel):
    element_id: int
    web_name: str
    team_short_name: str
    ml_own_pct: str
    status: PlayerStatus


class TemplateLeagueFacts(FactsModel):
    league_id: int
    league_status: Literal["complete", "partial"]
    n_entries: int
    expected_entries: int
    threshold: str
    pool_size: int
    owned_count: int
    lacking_count: int
    lacking: list[TemplateLeaguePlayer]
    rival_free_hits: RivalFreeHits | None = None  # a row from before T058 has none


class TemplateFacts(StrategyFacts):
    threshold: str
    pool_size: int
    owned_count: int
    lacking_count: int
    owned: list[TemplatePlayer]
    lacking: list[TemplatePlayer]
    leagues: list[TemplateLeagueFacts]


class Template:
    id = "template"
    title = "Template players"
    needs = frozenset({DataNeed.squad})
    uses_league_if_available = True

    def detect(self, ctx: StrategyContext) -> TemplateFacts:
        threshold = ctx.thresholds.template_ownership_pct
        slots = {player.element_id: player.squad_slot for player in ctx.squad.players.values()}
        available = {
            view.element_id: view
            for view in ctx.players
            if not view.removed and view.snapshot.status not in CANNOT_BE_BOUGHT
        }
        pool = sorted(
            (v for v in available.values() if v.snapshot.selected_by_percent >= threshold),
            key=lambda view: (-view.snapshot.selected_by_percent, view.element_id),
        )
        players = [
            TemplatePlayer(
                element_id=view.element_id,
                web_name=view.web_name,
                team_short_name=view.team_short_name,
                position=view.position,
                selected_by_percent=str(view.snapshot.selected_by_percent),
                status=view.snapshot.status,
                squad_slot=slots.get(view.element_id),
            )
            for view in pool
        ]
        owned = [player for player in players if player.squad_slot is not None]
        lacking = [player for player in players if player.squad_slot is None]
        return TemplateFacts(
            strategy_id=self.id,
            gameweek=ctx.gameweek,
            squad_as_of_gameweek=ctx.squad_as_of_gameweek,
            squad_from_gameweek=ctx.squad_from_gameweek,
            threshold=threshold_text(threshold),
            pool_size=len(players),
            owned_count=len(owned),
            lacking_count=len(lacking),
            owned=owned,
            lacking=lacking,
            leagues=[
                _league_facts(league, metrics, available, slots, threshold)
                for league, metrics in leagues_with_metrics(ctx)
            ],
        )

    def verdict(self, facts: StrategyFacts) -> Verdict:
        if isinstance(facts, NeedsDataFacts):
            return needs_data_verdict(self.title, facts)
        template = expect_facts(facts, TemplateFacts)
        lacks_any = template.lacking_count or any(x.lacking_count for x in template.leagues)
        return Verdict(
            strategy_id=self.id,
            outcome=VerdictOutcome.consider_action if lacks_any else VerdictOutcome.on_track,
            summary=" ".join([_overall_text(template), *map(_league_text, template.leagues)]),
            fact_refs=list(_fact_refs(template)),
        )


def _league_facts(
    league: LeagueContext,
    metrics: LeagueMetrics,
    available: Mapping[int, PlayerView],
    slots: Mapping[int, int],
    threshold: Decimal,
) -> TemplateLeagueFacts:
    """The same split inside one league, by ML-Own."""
    # An asset without a view is left out: nothing says that he can still be bought.
    pool = [
        asset
        for asset in metrics.assets
        if asset.ml_own_pct >= threshold and asset.element_id in available
    ]
    lacking = sorted(
        (asset for asset in pool if asset.element_id not in slots),
        key=lambda asset: (-asset.ml_own_pct, asset.element_id),
    )
    return TemplateLeagueFacts(
        league_id=metrics.league_id,
        league_status=metrics.status,
        n_entries=metrics.n_entries,
        expected_entries=metrics.expected_entries,
        threshold=threshold_text(threshold),
        pool_size=len(pool),
        owned_count=len(pool) - len(lacking),
        lacking_count=len(lacking),
        lacking=[
            TemplateLeaguePlayer(
                element_id=asset.element_id,
                web_name=available[asset.element_id].web_name,
                team_short_name=available[asset.element_id].team_short_name,
                ml_own_pct=str(asset.ml_own_pct),
                status=available[asset.element_id].snapshot.status,
            )
            for asset in lacking
        ],
        rival_free_hits=league.rival_free_hits,
    )


def _overall_text(facts: TemplateFacts) -> str:
    rule = f"(owned by at least {facts.threshold}% of all managers)"
    if facts.lacking_count == 0:
        return f"You own all {facts.pool_size} template players {rule}."
    names = name_list(f"{p.web_name} ({p.selected_by_percent}%)" for p in facts.lacking)
    return (
        f"You own {facts.owned_count} of the {facts.pool_size} template players {rule}. "
        f"You lack {facts.lacking_count}: {names}."
    )


def _league_text(league: TemplateLeagueFacts) -> str:
    text = (
        f"League {league.league_id} (ML-Own at least {league.threshold}): "
        f"you own {league.owned_count} of {league.pool_size}"
    )
    if league.lacking:
        names = name_list(f"{p.web_name} ({p.ml_own_pct}%)" for p in league.lacking)
        text += f"; you lack {names}"
    text += "."
    if league.league_status == "partial":
        text += f" Computed over {league.n_entries} of {league.expected_entries} entries (partial)."
    return text + rival_free_hits_text(league.rival_free_hits)


def _fact_refs(facts: TemplateFacts) -> Iterator[str]:
    yield from ("/threshold", "/pool_size", "/owned_count", "/lacking_count")
    for index in range(len(facts.lacking)):
        yield f"/lacking/{index}/web_name"
        yield f"/lacking/{index}/selected_by_percent"
    for number, league in enumerate(facts.leagues):
        base = f"/leagues/{number}"
        yield from (f"{base}/league_id", f"{base}/owned_count", f"{base}/pool_size")
        for index in range(len(league.lacking)):
            yield f"{base}/lacking/{index}/web_name"
            yield f"{base}/lacking/{index}/ml_own_pct"
        if league.league_status == "partial":
            yield from (f"{base}/n_entries", f"{base}/expected_entries")
        yield from rival_free_hits_refs(league.rival_free_hits, base)
