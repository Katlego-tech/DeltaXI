"""League metrics: what a private league owns and how exposed I am to it.

Pure functions over deadline picks: no I/O and no clock. Percentages are computed from integers and
rounded once, when an asset row is built; ordering always uses the integers.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from app.numbers import round_half_up_2dp

SQUAD_SLOTS = list(range(1, 16))
MULTIPLIERS = range(4)


class NoPicksError(Exception):
    """No entry of the league has picks for the gameweek."""


class MissingPicksError(Exception):
    """A manager whose picks are required has none."""

    def __init__(self, manager_id: int) -> None:
        super().__init__(f"no picks for manager {manager_id}")
        self.manager_id = manager_id


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class PickRow(_Frozen):
    """One deadline pick. `multiplier` is FPL's own value, so chips need no special handling."""

    manager_id: int
    element_id: int
    multiplier: int
    position: int


class LeagueEntryRow(_Frozen):
    """One line of the league standings."""

    manager_id: int
    rank: int
    total: int


class LeagueAssetMetric(_Frozen):
    element_id: int
    owners_count: int
    ml_own_pct: Decimal
    sum_multiplier: int
    ml_eo_pct: Decimal
    my_multiplier: int
    net_exposure_pp: Decimal


class LeagueMetrics(_Frozen):
    league_id: int
    gameweek: int
    status: Literal["complete", "partial"]
    n_entries: int
    expected_entries: int
    missing_entry_ids: list[int]
    assets: list[LeagueAssetMetric]
    rank_threat: list[LeagueAssetMetric]
    computed_at: AwareDatetime


class DifferentialRow(_Frozen):
    element_id: int
    my_multiplier: int
    rival_multiplier: int
    delta: int


class LeaderComparison(_Frozen):
    rival_manager_id: int
    compared_against: Literal["leader", "second"]
    rows: list[DifferentialRow]


def league_metrics(
    league_id: int,
    gameweek: int,
    picks: Sequence[PickRow],
    me: int,
    expected_entry_ids: Sequence[int],
    computed_at: datetime,
) -> LeagueMetrics:
    """Ownership and exposure of every asset, over the entries that have picks."""
    expected = set(expected_entry_ids)
    squads = _squads(picks, expected)
    if not squads:
        raise NoPicksError(f"no picks for league {league_id} gameweek {gameweek}")
    if me not in expected:
        raise ValueError(f"manager {me} is not an entry of league {league_id}")
    if me not in squads:
        raise MissingPicksError(me)

    multipliers: defaultdict[int, list[int]] = defaultdict(list)
    for squad in squads.values():
        for element_id, multiplier in squad.items():
            multipliers[element_id].append(multiplier)

    n_entries = len(squads)
    assets = [
        _asset_metric(element_id, owned, squads[me].get(element_id, 0), n_entries)
        for element_id, owned in multipliers.items()
    ]
    assets.sort(key=lambda asset: (-asset.sum_multiplier, asset.element_id))
    missing = sorted(expected - squads.keys())
    return LeagueMetrics(
        league_id=league_id,
        gameweek=gameweek,
        status="partial" if missing else "complete",
        n_entries=n_entries,
        expected_entries=len(expected),
        missing_entry_ids=missing,
        assets=assets,
        rank_threat=rank_threat(assets, n_entries),
        computed_at=computed_at,
    )


def rank_threat(assets: Sequence[LeagueAssetMetric], n_entries: int) -> list[LeagueAssetMetric]:
    """Assets with negative net exposure: most negative first, then highest ML-EO, then id."""

    def exposure(asset: LeagueAssetMetric) -> int:
        """Net exposure x N / 100, which is an exact integer."""
        return n_entries * asset.my_multiplier - asset.sum_multiplier

    return sorted(
        (asset for asset in assets if exposure(asset) < 0),
        key=lambda asset: (exposure(asset), -asset.sum_multiplier, asset.element_id),
    )


def _squads(picks: Sequence[PickRow], expected: set[int]) -> Mapping[int, Mapping[int, int]]:
    """Each manager's multiplier per element. Refuses anything but whole, valid squads."""
    rows_by_manager: defaultdict[int, list[PickRow]] = defaultdict(list)
    for row in picks:
        rows_by_manager[row.manager_id].append(row)

    squads: dict[int, dict[int, int]] = {}
    for manager_id, rows in rows_by_manager.items():
        if manager_id not in expected:
            raise ValueError(f"picks for manager {manager_id}, who is not an expected entry")
        squad = {row.element_id: row.multiplier for row in rows}
        if len(squad) != len(SQUAD_SLOTS) or sorted(row.position for row in rows) != SQUAD_SLOTS:
            raise ValueError(f"manager {manager_id} does not have 15 distinct picks in slots 1-15")
        if any(multiplier not in MULTIPLIERS for multiplier in squad.values()):
            raise ValueError(f"manager {manager_id} has a multiplier outside 0-3")
        squads[manager_id] = squad
    return squads


def _asset_metric(
    element_id: int, owned: Sequence[int], mine: int, n_entries: int
) -> LeagueAssetMetric:
    """One asset row, from the multiplier of every entry that owns it."""
    playing = sum(multiplier > 0 for multiplier in owned)
    total = sum(owned)
    return LeagueAssetMetric(
        element_id=element_id,
        owners_count=len(owned),
        ml_own_pct=round_half_up_2dp(100 * playing, n_entries),
        sum_multiplier=total,
        ml_eo_pct=round_half_up_2dp(100 * total, n_entries),
        my_multiplier=mine,
        net_exposure_pp=round_half_up_2dp(100 * mine * n_entries - 100 * total, n_entries),
    )


def pick_comparison_target(
    entries: Sequence[LeagueEntryRow], me: int
) -> tuple[int, Literal["leader", "second"]]:
    """Whom to compare me with: the leader or, when I lead, second place."""
    if all(entry.manager_id != me for entry in entries):
        raise ValueError(f"manager {me} is not in the standings")
    ranked = sorted(entries, key=lambda entry: (entry.rank, -entry.total, entry.manager_id))
    if ranked[0].manager_id != me:
        return ranked[0].manager_id, "leader"
    if len(ranked) < 2:
        raise ValueError(f"manager {me} is the only entry")
    return ranked[1].manager_id, "second"


def differential_vs(picks: Sequence[PickRow], me: int, rival: int) -> list[DifferentialRow]:
    """Assets whose multiplier differs between us: the biggest difference first, then by id."""
    if me == rival:
        raise ValueError(f"manager {me} cannot be compared with themselves")
    mine, theirs = (
        {row.element_id: row.multiplier for row in picks if row.manager_id == manager_id}
        for manager_id in (me, rival)
    )
    if not mine:
        raise MissingPicksError(me)
    if not theirs:
        raise MissingPicksError(rival)
    rows = [
        DifferentialRow(
            element_id=element_id,
            my_multiplier=mine.get(element_id, 0),
            rival_multiplier=theirs.get(element_id, 0),
            delta=mine.get(element_id, 0) - theirs.get(element_id, 0),
        )
        for element_id in mine.keys() | theirs.keys()
    ]
    return sorted(
        (row for row in rows if row.delta != 0), key=lambda row: (-abs(row.delta), row.element_id)
    )


def leader_comparison(
    picks: Sequence[PickRow], entries: Sequence[LeagueEntryRow], me: int
) -> LeaderComparison:
    rival, compared_against = pick_comparison_target(entries, me)
    return LeaderComparison(
        rival_manager_id=rival,
        compared_against=compared_against,
        rows=differential_vs(picks, me, rival),
    )
