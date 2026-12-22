"""Chip timing: the chips I still have, and the blank and double gameweeks they could be for."""

from collections import Counter
from collections.abc import Iterator
from typing import Literal

from app.models import ChipName, ChipWindow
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
from app.strategies._common import CHIP_NAMES, name_list


class ChipAvailable(FactsModel):
    name: ChipName
    window_start_gameweek: int
    window_stop_gameweek: int
    gameweeks_left: int
    expires_this_gameweek: bool


class SpecialGameweek(FactsModel):
    gameweek: int
    kind: Literal["blank", "double"]
    team_short_names: list[str]
    squad_player_ids: list[int]
    squad_player_count: int


class ChipsFacts(StrategyFacts):
    chips_count: int
    chips_available: list[ChipAvailable]
    scan_through_gameweek: int | None
    special_gameweeks: list[SpecialGameweek]
    unscheduled_fixture_count: int


class Chips:
    id = "chips"
    title = "Chip timing"
    needs = frozenset({DataNeed.squad})
    uses_league_if_available = False

    def detect(self, ctx: StrategyContext) -> ChipsFacts:
        windows = sorted(
            (window for window in ctx.chip_windows if _is_available(window, ctx)),
            key=lambda window: (window.stop_event, window.name.value),
        )
        scan_through = max((window.stop_event for window in windows), default=None)
        return ChipsFacts(
            strategy_id=self.id,
            gameweek=ctx.gameweek,
            squad_as_of_gameweek=ctx.squad_as_of_gameweek,
            squad_from_gameweek=ctx.squad_from_gameweek,
            chips_count=len(windows),
            chips_available=[
                ChipAvailable(
                    name=window.name,
                    window_start_gameweek=window.start_event,
                    window_stop_gameweek=window.stop_event,
                    gameweeks_left=window.stop_event - ctx.gameweek + 1,
                    expires_this_gameweek=window.stop_event == ctx.gameweek,
                )
                for window in windows
            ],
            scan_through_gameweek=scan_through,
            special_gameweeks=(
                [] if scan_through is None else list(_special_gameweeks(ctx, scan_through))
            ),
            unscheduled_fixture_count=sum(row.gameweek is None for row in ctx.fixtures),
        )

    def verdict(self, facts: StrategyFacts) -> Verdict:
        if isinstance(facts, NeedsDataFacts):
            return needs_data_verdict(self.title, facts)
        chips = expect_facts(facts, ChipsFacts)
        if chips.chips_count == 0:
            return Verdict(
                strategy_id=self.id,
                outcome=VerdictOutcome.not_applicable,
                summary=f"You have no chips available in gameweek {chips.gameweek}.",
                fact_refs=["/chips_count", "/gameweek"],
            )
        worth_acting = chips.special_gameweeks or any(
            chip.expires_this_gameweek for chip in chips.chips_available
        )
        return Verdict(
            strategy_id=self.id,
            outcome=VerdictOutcome.consider_action if worth_acting else VerdictOutcome.on_track,
            summary=_summary(chips),
            fact_refs=list(_fact_refs(chips)),
        )


def _is_available(window: ChipWindow, ctx: StrategyContext) -> bool:
    """Open in the context's gameweek, and the chip was not played inside this window."""
    return window.start_event <= ctx.gameweek <= window.stop_event and not any(
        play.name == window.name and window.start_event <= play.gameweek <= window.stop_event
        for play in ctx.chip_plays
    )


def _special_gameweeks(ctx: StrategyContext, scan_through: int) -> Iterator[SpecialGameweek]:
    squad = sorted(ctx.squad.players.values(), key=lambda player: player.squad_slot)
    for gameweek in range(ctx.gameweek, scan_through + 1):
        counts = Counter(
            team_id
            for row in ctx.fixtures
            if row.gameweek == gameweek
            for team_id in (row.team_h_id, row.team_a_id)
        )
        blanks = {team.id: team.short_name for team in ctx.teams if counts[team.id] == 0}
        doubles = {team.id: team.short_name for team in ctx.teams if counts[team.id] >= 2}
        kinds: tuple[tuple[Literal["blank", "double"], dict[int, str]], ...] = (
            ("blank", blanks),
            ("double", doubles),
        )
        for kind, teams in kinds:
            if teams:
                players = [player.element_id for player in squad if player.team_id in teams]
                yield SpecialGameweek(
                    gameweek=gameweek,
                    kind=kind,
                    team_short_names=sorted(teams.values()),
                    squad_player_ids=players,
                    squad_player_count=len(players),
                )


def _summary(facts: ChipsFacts) -> str:
    names = name_list(CHIP_NAMES[chip.name] for chip in facts.chips_available)
    chips = "chip" if facts.chips_count == 1 else "chips"
    sentences = [f"You have {facts.chips_count} {chips} available: {names}."]
    sentences += [
        f"{special.kind.capitalize()} gameweek {special.gameweek}: "
        f"{name_list(special.team_short_names)} ({special.squad_player_count} of your players)."
        for special in facts.special_gameweeks
    ]
    if not facts.special_gameweeks:
        sentences.append(
            "No blank or double gameweek is scheduled up to gameweek "
            f"{facts.scan_through_gameweek}."
        )
    sentences += [
        f"{CHIP_NAMES[chip.name]} expires after gameweek {chip.window_stop_gameweek}."
        for chip in facts.chips_available
        if chip.expires_this_gameweek
    ]
    return " ".join(sentences)


def _fact_refs(facts: ChipsFacts) -> Iterator[str]:
    yield "/chips_count"
    for index in range(len(facts.chips_available)):
        yield f"/chips_available/{index}/name"
    yield "/scan_through_gameweek"
    for index in range(len(facts.special_gameweeks)):
        for field in ("gameweek", "team_short_names", "squad_player_count"):
            yield f"/special_gameweeks/{index}/{field}"
    for index, chip in enumerate(facts.chips_available):
        if chip.expires_this_gameweek:
            yield f"/chips_available/{index}/window_stop_gameweek"
