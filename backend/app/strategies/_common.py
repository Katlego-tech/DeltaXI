"""Small helpers shared by the strategies. Rounding lives in `app.numbers`."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from decimal import Decimal

from app.metrics import LeagueEntryRow, LeagueMetrics
from app.models import ChipName, Fixture, LeagueEntry, PlayerStatus
from app.strategies import LeagueContext, RivalFreeHits, StrategyContext

NEXT_WINDOW = PREV_WINDOW = 5  # gameweeks
STARTERS = 11
NOT_EXPECTED_TO_PLAY = frozenset({PlayerStatus.i, PlayerStatus.s, PlayerStatus.u, PlayerStatus.n})

# What a verdict calls a chip, in FPL's own spelling: the words of `CHIPS` in the frontend's
# `lib/words.ts`.
CHIP_NAMES: Mapping[ChipName, str] = {
    ChipName.wildcard: "Wildcard",
    ChipName.freehit: "Free Hit",
    ChipName.bboost: "Bench Boost",
    ChipName.triple_captain: "Triple Captain",
}
# Why my captain is not an option, by `IneligibleReason`: the words of `reasonOf` in the frontend's
# `captaincy-facts.tsx`.
INELIGIBLE_REASONS: Mapping[str, str] = {
    "bench": "on your bench",
    "status_i": "injured",
    "status_s": "suspended",
    "status_u": "unavailable",
    "status_n": "not in their team\u2019s squad list",
    "blank": "without a fixture in gameweek {gameweek}",
}


def fdr_values(fixtures: Sequence[Fixture], team_id: int, lo_gw: int, hi_gw: int) -> list[int]:
    """The team's difficulties in gameweeks `lo_gw` to `hi_gw`. Unscheduled fixtures never count."""
    return [
        row.team_h_difficulty if row.team_h_id == team_id else row.team_a_difficulty
        for row in fixtures
        if row.gameweek is not None
        and lo_gw <= row.gameweek <= hi_gw
        and team_id in (row.team_h_id, row.team_a_id)
    ]


def standing_rows(entries: Iterable[LeagueEntry]) -> list[LeagueEntryRow]:
    """Stored standings as the metrics read them."""
    return [
        LeagueEntryRow(manager_id=entry.manager_id, rank=entry.rank, total=entry.total)
        for entry in entries
    ]


def leagues_with_metrics(ctx: StrategyContext) -> list[tuple[LeagueContext, LeagueMetrics]]:
    """By id."""
    found = [(league, league.metrics) for league in ctx.leagues if league.metrics is not None]
    return sorted(found, key=lambda pair: pair[1].league_id)


def rival_free_hits_text(told: RivalFreeHits | None) -> str:
    """The sentence a league's part of a summary ends with, after a space, or nothing."""
    if told is None:
        return ""
    chip, back, kept = CHIP_NAMES[ChipName(told.chip)], told.earlier_squads, told.free_hit_squads
    if back and kept:  # their sum is not a fact
        return (
            f" Some of your rivals played {chip} in GW{told.gameweek}: the squad FPL has given "
            f"back is counted for {back}, and for {kept} more it is not stored, so the {chip} "
            "squad is counted."
        )
    if kept == 0:
        whose = "them" if back == 1 else "each"
        which = f"the squad FPL has given back to {whose} is counted"
    else:
        which = f"their earlier squad is not stored, so the {chip} squad is counted"
    return f" {back + kept} of your rivals played {chip} in GW{told.gameweek}; {which}."


def rival_free_hits_refs(told: RivalFreeHits | None, base: str = "") -> Iterator[str]:
    """What that sentence cites. `base` is the pointer of the league's block."""
    if told is not None:
        yield from (f"{base}/rival_free_hits/{field}" for field in RivalFreeHits.model_fields)


def name_list(names: Iterable[str]) -> str:
    return ", ".join(names) or "none"


def threshold_text(value: Decimal) -> str:
    """A threshold as text, with at least one decimal place: 60 is "60.0", 3.67 is "3.67"."""
    exponent = value.as_tuple().exponent
    has_decimals = isinstance(exponent, int) and exponent < 0
    return str(value) if has_decimals else f"{value:.1f}"
