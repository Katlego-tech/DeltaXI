"""League metrics, checked against the hand-computed example league.

INVENTED DATA: the league, managers and players in `fixtures/metrics/invented_league.json`, and
every league built in this file, are made up. They are not real FPL players, entries or leagues.
"""

import json
import random
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from app.metrics import (
    LeagueAssetMetric,
    LeagueMetrics,
    MissingPicksError,
    NoPicksError,
    PickRow,
    league_metrics,
    rank_threat,
)
from app.numbers import round_half_up_2dp

LEAGUE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/metrics/invented_league.json").read_text()
)
ME: int = LEAGUE["me"]
EXPECTED: dict[str, Any] = LEAGUE["expected"]
COMPUTED_AT = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def squad(manager_id: int, slots: Sequence[Sequence[int]]) -> list[PickRow]:
    """Pick rows from `[element_id, multiplier]` pairs in slot order."""
    return [
        PickRow(manager_id=manager_id, element_id=element, multiplier=multiplier, position=slot)
        for slot, (element, multiplier) in enumerate(slots, start=1)
    ]


def example_picks(*managers: int) -> list[PickRow]:
    """The example league's rows, for `managers` only when any are named."""
    return [
        row
        for manager, slots in LEAGUE["picks"].items()
        if not managers or int(manager) in managers
        for row in squad(int(manager), slots)
    ]


def compute(
    picks: Sequence[PickRow], expected_entry_ids: Sequence[int], me: int = ME
) -> LeagueMetrics:
    return league_metrics(
        LEAGUE["league_id"], LEAGUE["gameweek"], picks, me, expected_entry_ids, COMPUTED_AT
    )


def by_element(metrics: LeagueMetrics) -> dict[int, LeagueAssetMetric]:
    return {asset.element_id: asset for asset in metrics.assets}


@pytest.fixture
def example() -> LeagueMetrics:
    return compute(example_picks(), LEAGUE["expected_entry_ids"])


def test_every_asset_matches_the_worked_table_in_order(example: LeagueMetrics) -> None:
    assert [asset.model_dump(mode="json") for asset in example.assets] == EXPECTED["assets"]


def test_a_complete_league_says_so(example: LeagueMetrics) -> None:
    assert example.model_dump(mode="json", exclude={"assets", "rank_threat"}) == {
        "league_id": 900,
        "gameweek": 12,
        "status": "complete",
        "n_entries": 4,
        "expected_entries": 4,
        "missing_entry_ids": [],
        "computed_at": "2026-11-28T12:00:00Z",
    }


@pytest.mark.parametrize(
    ("element_id", "ml_own", "ml_eo", "mine", "net_exposure"),
    [
        pytest.param(9008, "100.00", "175.00", 2, "25.00", id="triple captain adds 3"),
        pytest.param(9010, "100.00", "125.00", 1, "-25.00", id="rival captain adds 2"),
        pytest.param(9003, "100.00", "100.00", 1, "0.00", id="bench boost, others start it"),
        pytest.param(9021, "25.00", "25.00", 0, "-25.00", id="bench boost bench only"),
        pytest.param(9012, "50.00", "50.00", 0, "-50.00", id="benched by me"),
        pytest.param(9009, "25.00", "25.00", 1, "75.00", id="mine alone"),
        pytest.param(9016, "50.00", "75.00", 0, "-75.00", id="rivals only"),
        pytest.param(9015, "0.00", "0.00", 0, "0.00", id="bench only"),
    ],
)
def test_named_cases(
    example: LeagueMetrics,
    element_id: int,
    ml_own: str,
    ml_eo: str,
    mine: int,
    net_exposure: str,
) -> None:
    asset = by_element(example)[element_id]
    assert (asset.ml_own_pct, asset.ml_eo_pct) == (Decimal(ml_own), Decimal(ml_eo))
    assert (asset.my_multiplier, asset.net_exposure_pp) == (mine, Decimal(net_exposure))


def test_rank_threat_is_most_negative_first_then_eo_then_element(example: LeagueMetrics) -> None:
    threat_ids = EXPECTED["rank_threat_element_ids"]
    assert [asset.element_id for asset in example.rank_threat] == threat_ids

    reversed_assets = list(reversed(example.assets))
    assert rank_threat(reversed_assets, example.n_entries) == example.rank_threat


def test_rank_threat_is_empty_when_nothing_is_negative() -> None:
    alone = compute(example_picks(ME), [ME])
    assert alone.n_entries == 1
    assert alone.rank_threat == []


def test_a_missing_entry_makes_the_result_partial(example: LeagueMetrics) -> None:
    variant = LEAGUE["variant_partial"]
    partial = compute(example_picks(), variant["expected_entry_ids"])

    assert partial.model_dump(include=set(variant["expected"])) == variant["expected"]
    assert partial.assets == example.assets
    assert partial.rank_threat == example.rank_threat


def test_missing_entries_are_listed_in_ascending_order() -> None:
    partial = compute(example_picks(), [107, 104, 103, 105, 102, 101, 106])
    assert partial.missing_entry_ids == [105, 106, 107]


def test_percentages_are_over_the_entries_present_and_rounded_once() -> None:
    three = compute(example_picks(101, 102, 103), LEAGUE["expected_entry_ids"])
    assets = by_element(three)

    assert (three.status, three.n_entries, three.missing_entry_ids) == ("partial", 3, [104])
    assert assets[9008].ml_eo_pct == Decimal("200.00")
    assert assets[9012].ml_own_pct == Decimal("33.33")
    assert assets[9012].net_exposure_pp == Decimal("-33.33")
    assert assets[9007].ml_eo_pct == Decimal("100.00")


def test_ties_round_away_from_zero() -> None:
    managers = range(1, 33)
    shared = [[element, 1] for element in range(1, 11)]
    bench = [[element, 0] for element in range(11, 15)]
    picks = [
        row
        for manager in managers
        for row in squad(manager, [*shared, [99 if manager == 32 else 15, 1], *bench])
    ]

    owned_by_one = by_element(compute(picks, managers, me=1))[99]

    assert (owned_by_one.ml_own_pct, owned_by_one.ml_eo_pct) == (Decimal("3.13"), Decimal("3.13"))
    assert owned_by_one.net_exposure_pp == Decimal("-3.13")


@pytest.mark.parametrize(
    ("numerator", "denominator", "rounded"),
    [
        (100, 32, "3.13"),
        (-100, 32, "-3.13"),
        (100, 3, "33.33"),
        (200, 3, "66.67"),
        (0, 5, "0.00"),
    ],
)
def test_round_half_up_2dp(numerator: int, denominator: int, rounded: str) -> None:
    assert str(round_half_up_2dp(numerator, denominator)) == rounded


def test_no_entry_with_picks() -> None:
    with pytest.raises(NoPicksError):
        compute([], LEAGUE["expected_entry_ids"])


def test_my_picks_are_missing() -> None:
    with pytest.raises(MissingPicksError) as missing:
        compute(example_picks(102, 103, 104), LEAGUE["expected_entry_ids"])
    assert missing.value.manager_id == ME


def test_i_am_not_in_the_league() -> None:
    with pytest.raises(ValueError, match="999"):
        compute(example_picks(), LEAGUE["expected_entry_ids"], me=999)


def test_picks_of_a_manager_outside_the_league() -> None:
    with pytest.raises(ValueError, match="104"):
        compute(example_picks(), [101, 102, 103])


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param({"element_id": 9001}, id="element twice"),
        pytest.param({"position": 14}, id="slot twice"),
        pytest.param({"position": 16}, id="slot outside 1 to 15"),
        pytest.param({"multiplier": 4}, id="multiplier above 3"),
        pytest.param({"multiplier": -1}, id="multiplier below 0"),
    ],
)
def test_a_malformed_pick_is_refused(broken: dict[str, int]) -> None:
    *picks, last = example_picks()
    picks.append(last.model_copy(update=broken))
    with pytest.raises(ValueError, match="104"):
        compute(picks, LEAGUE["expected_entry_ids"])


def test_a_short_squad_is_refused() -> None:
    with pytest.raises(ValueError, match="104"):
        compute(example_picks()[:-1], LEAGUE["expected_entry_ids"])


@pytest.mark.parametrize("seed", range(25))
def test_any_league_keeps_the_invariants(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311 - repeatable test data, not a secret
    managers = range(1, rng.randint(1, 40) + 1)
    picks = [
        row
        for manager in managers
        for row in squad(manager, [[e, rng.randint(0, 3)] for e in rng.sample(range(1, 61), 15)])
    ]
    n = len(managers)

    metrics = compute(picks, managers, me=1)

    assert sum(asset.sum_multiplier for asset in metrics.assets) == sum(
        row.multiplier for row in picks
    )
    assert {asset.element_id for asset in metrics.assets} == {row.element_id for row in picks}
    for asset in metrics.assets:
        exact = Fraction(100 * (n * asset.my_multiplier - asset.sum_multiplier), n)
        assert abs(Fraction(asset.net_exposure_pp) - exact) <= Fraction(1, 200)
        assert asset.ml_own_pct <= 100
    assert {asset.element_id for asset in metrics.rank_threat} == {
        asset.element_id for asset in metrics.assets if asset.net_exposure_pp < 0
    }
