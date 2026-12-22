"""Fixture swings: teams whose next fixtures are much easier or harder than their last ones."""

from collections.abc import Iterator
from decimal import Decimal
from typing import Literal

from app.numbers import fdr_average, round_half_up_2dp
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
from app.strategies._common import (
    NEXT_WINDOW,
    PREV_WINDOW,
    fdr_values,
    name_list,
    threshold_text,
)


class TeamSwing(FactsModel):
    team_id: int
    team_short_name: str
    prev5_avg_fdr: str
    next5_avg_fdr: str
    delta: str  # signed: negative is easier
    direction: Literal["easier", "harder"]


class SwingPlayer(FactsModel):
    element_id: int
    web_name: str
    team_short_name: str
    squad_slot: int
    delta: str


class FixtureSwingsFacts(StrategyFacts):
    threshold: str
    teams_evaluated: int
    next_window_gameweeks: int
    prev_window_gameweeks: int
    swings_count: int
    swings: list[TeamSwing]
    right_side: list[SwingPlayer]
    wrong_side: list[SwingPlayer]


class FixtureSwings:
    id = "fixture_swings"
    title = "Fixture swings"
    needs = frozenset({DataNeed.squad})
    uses_league_if_available = False

    def detect(self, ctx: StrategyContext) -> FixtureSwingsFacts:
        threshold = ctx.thresholds.fixture_swing_fdr
        evaluated = list(_team_changes(ctx))
        swings = sorted(
            (team for team in evaluated if abs(Decimal(team.delta)) >= threshold),
            key=lambda team: (-abs(Decimal(team.delta)), team.team_short_name),
        )
        return FixtureSwingsFacts(
            strategy_id=self.id,
            gameweek=ctx.gameweek,
            squad_as_of_gameweek=ctx.squad_as_of_gameweek,
            squad_from_gameweek=ctx.squad_from_gameweek,
            threshold=threshold_text(threshold),
            teams_evaluated=len(evaluated),
            next_window_gameweeks=NEXT_WINDOW,
            prev_window_gameweeks=PREV_WINDOW,
            swings_count=len(swings),
            swings=swings,
            right_side=_squad_players(ctx, swings, "easier"),
            wrong_side=_squad_players(ctx, swings, "harder"),
        )

    def verdict(self, facts: StrategyFacts) -> Verdict:
        if isinstance(facts, NeedsDataFacts):
            return needs_data_verdict(self.title, facts)
        found = expect_facts(facts, FixtureSwingsFacts)
        return Verdict(
            strategy_id=self.id,
            outcome=(
                VerdictOutcome.consider_action if found.wrong_side else VerdictOutcome.on_track
            ),
            summary=_summary(found),
            fact_refs=list(_fact_refs(found)),
        )


def _team_changes(ctx: StrategyContext) -> Iterator[TeamSwing]:
    """The change of every team that has a fixture in both windows, whatever its size."""
    current = ctx.squad_as_of_gameweek
    for team in ctx.teams:
        ahead = fdr_values(ctx.fixtures, team.id, current + 1, current + NEXT_WINDOW)
        behind = fdr_values(ctx.fixtures, team.id, current - PREV_WINDOW + 1, current)
        next_average, prev_average = fdr_average(ahead), fdr_average(behind)
        if next_average is None or prev_average is None:
            continue
        # Rounded once, from the exact difference rather than from the two rounded averages.
        delta = round_half_up_2dp(
            sum(ahead) * len(behind) - sum(behind) * len(ahead), len(ahead) * len(behind)
        )
        yield TeamSwing(
            team_id=team.id,
            team_short_name=team.short_name,
            prev5_avg_fdr=str(prev_average),
            next5_avg_fdr=str(next_average),
            delta=str(delta),
            direction="easier" if delta < 0 else "harder",
        )


def _squad_players(
    ctx: StrategyContext, swings: list[TeamSwing], direction: Literal["easier", "harder"]
) -> list[SwingPlayer]:
    deltas = {swing.team_id: swing.delta for swing in swings if swing.direction == direction}
    return [
        SwingPlayer(
            element_id=player.element_id,
            web_name=player.web_name,
            team_short_name=player.team_short_name,
            squad_slot=player.squad_slot,
            delta=deltas[player.team_id],
        )
        for player in sorted(ctx.squad.players.values(), key=lambda player: player.squad_slot)
        if player.team_id in deltas
    ]


def _summary(facts: FixtureSwingsFacts) -> str:
    text = f"Teams swinging by at least {facts.threshold} FDR: {facts.swings_count}"
    if not facts.swings:
        return f"{text}."
    teams = "; ".join(
        f"{swing.team_short_name}, previous {facts.prev_window_gameweeks} average "
        f"{swing.prev5_avg_fdr}, next {facts.next_window_gameweeks} average "
        f"{swing.next5_avg_fdr}, change {swing.delta}"
        for swing in facts.swings
    )
    right = name_list(player.web_name for player in facts.right_side)
    wrong = name_list(player.web_name for player in facts.wrong_side)
    return f"{text} ({teams}). Your players on the right side: {right}. On the wrong side: {wrong}."


def _fact_refs(facts: FixtureSwingsFacts) -> Iterator[str]:
    yield from (
        "/threshold",
        "/swings_count",
        "/prev_window_gameweeks",
        "/next_window_gameweeks",
    )
    for index in range(len(facts.swings)):
        for field in ("team_short_name", "prev5_avg_fdr", "next5_avg_fdr", "delta"):
            yield f"/swings/{index}/{field}"
    for index in range(len(facts.right_side)):
        yield f"/right_side/{index}/web_name"
    for index in range(len(facts.wrong_side)):
        yield f"/wrong_side/{index}/web_name"
