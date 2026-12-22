"""Small helpers shared by the strategies. Rounding lives in `app.numbers`."""

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal

from app.metrics import LeagueEntryRow
from app.models import ChipName, Fixture, LeagueEntry, PlayerStatus

NEXT_WINDOW = PREV_WINDOW = 5  # gameweeks
STARTERS = 11
NOT_EXPECTED_TO_PLAY = frozenset({PlayerStatus.i, PlayerStatus.s, PlayerStatus.u, PlayerStatus.n})

# What a verdict calls a chip: the words of `CHIPS` in the frontend's `lib/words.ts`.
CHIP_NAMES: Mapping[ChipName, str] = {
    ChipName.wildcard: "Wildcard",
    ChipName.freehit: "Free hit",
    ChipName.bboost: "Bench boost",
    ChipName.triple_captain: "Triple captain",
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


def name_list(names: Iterable[str]) -> str:
    return ", ".join(names) or "none"


def threshold_text(value: Decimal) -> str:
    """A threshold as text, with at least one decimal place: 60 is "60.0", 3.67 is "3.67"."""
    exponent = value.as_tuple().exponent
    has_decimals = isinstance(exponent, int) and exponent < 0
    return str(value) if has_decimals else f"{value:.1f}"
