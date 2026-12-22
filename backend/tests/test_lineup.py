"""The lineup as set at the deadline, restored from every recorded finished-gameweek squad."""

import json
from collections import Counter
from typing import Any

import pytest
from fake_fpl import FIXTURES, recorded

from app.fpl_client import EntryPicksResponse, Pick
from app.ingest.lineup import deadline_lineup
from app.ingest.runs import RunFailed
from app.models import Position

FINISHED = {
    path.name: EntryPicksResponse.model_validate_json(path.read_bytes())
    for path in sorted(FIXTURES.glob("picks_*_gw15.json"))
}
SUBSTITUTED = {name: sent for name, sent in FINISHED.items() if sent.automatic_subs}
TRIPLE_CAPTAIN = EntryPicksResponse.model_validate_json(recorded("picks_1_gw16.json"))
UNTOUCHED = {name: sent for name, sent in FINISHED.items() if name not in SUBSTITUTED} | {
    "picks_1_gw16.json": TRIPLE_CAPTAIN
}
BENCH_BOOST = {name: sent for name, sent in FINISHED.items() if sent.active_chip == "bboost"}
POSITIONS = {
    element["id"]: Position(element["element_type"])
    for element in json.loads(recorded("bootstrap-static.json"))["elements"]
}
TWO_SUBSTITUTIONS = "picks_25609_gw15.json"


def slots(picks: list[Pick]) -> list[tuple[int, int, int]]:
    return sorted(
        ((pick.element, pick.position, pick.multiplier) for pick in picks), key=lambda row: row[1]
    )


def starting_positions(picks: list[Pick]) -> list[Position]:
    return [POSITIONS[element] for element, slot, _ in slots(picks) if slot <= 11]


def test_the_recordings_are_the_ones_the_design_counts() -> None:
    assert len(FINISHED) == 80
    assert len(SUBSTITUTED) == 61
    assert sum(len(sent.automatic_subs) for sent in SUBSTITUTED.values()) == 69
    assert len(BENCH_BOOST) == 2


@pytest.mark.parametrize("name", FINISHED)
def test_a_restored_lineup_is_one_a_manager_could_have_set(name: str) -> None:
    sent = FINISHED[name]
    lineup = deadline_lineup(sent, POSITIONS)
    assert [pick.position for pick in sorted(lineup, key=lambda pick: pick.position)] == list(
        range(1, 16)
    )
    by_slot = {pick.position: POSITIONS[pick.element] for pick in lineup}
    starters = Counter(position for slot, position in by_slot.items() if slot <= 11)
    assert starters.total() == 11
    assert by_slot[1] == by_slot[12] == Position.GKP
    assert starters[Position.GKP] == 1
    assert starters[Position.DEF] >= 3
    assert starters[Position.FWD] >= 1

    expected = {"bboost": 16, "3xc": 13}.get(sent.active_chip or "", 12)
    assert sum(pick.multiplier for pick in lineup) == expected

    # Only slots and multipliers may differ from what FPL sent.
    kept = {"element", "is_captain", "is_vice_captain"}
    assert [pick.model_dump(include=kept) for pick in lineup] == [
        pick.model_dump(include=kept) for pick in sent.picks
    ]


@pytest.mark.parametrize("name", FINISHED)
def test_the_starters_are_in_position_order_as_fpl_sends_them(name: str) -> None:
    sent = FINISHED[name]
    for picks in (sent.picks, deadline_lineup(sent, POSITIONS)):
        starters = starting_positions(picks)
        assert starters == sorted(starters)


@pytest.mark.parametrize("name", SUBSTITUTED)
def test_the_replaced_starters_start_and_the_substitutes_are_benched(name: str) -> None:
    sent = SUBSTITUTED[name]
    slot = {pick.element: pick.position for pick in deadline_lineup(sent, POSITIONS)}
    for substitution in sent.automatic_subs:
        assert slot[substitution.element_out] <= 11 < slot[substitution.element_in]


@pytest.mark.parametrize("name", UNTOUCHED)
def test_without_substitutions_the_lineup_is_what_fpl_sent(name: str) -> None:
    sent = UNTOUCHED[name]
    assert deadline_lineup(sent, POSITIONS) == sent.picks


def test_the_triple_captain_counts_three_times() -> None:
    assert sum(pick.multiplier for pick in deadline_lineup(TRIPLE_CAPTAIN, POSITIONS)) == 13


@pytest.mark.parametrize("name", BENCH_BOOST)
def test_bench_boost_counts_the_whole_squad(name: str) -> None:
    lineup = deadline_lineup(BENCH_BOOST[name], POSITIONS)
    assert [pick.multiplier for pick in lineup if not pick.is_captain] == [1] * 14


def test_two_substitutions_undone_by_hand() -> None:
    """FPL sent 346 in slot 10 for 112 (slot 13), and 334 in slot 4 for 356 (slot 15).

    112 is a defender, so from slot 10 he moves behind the defenders in slots 2 to 4, and the five
    midfielders move down one slot each.
    """
    assert slots(deadline_lineup(FINISHED[TWO_SUBSTITUTIONS], POSITIONS)) == [
        (1, 1, 1),
        (504, 2, 1),
        (115, 3, 1),
        (356, 4, 1),
        (112, 5, 1),
        (154, 6, 1),
        (124, 7, 1),
        (480, 8, 1),
        (368, 9, 1),
        (366, 10, 1),
        (411, 11, 2),
        (251, 12, 0),
        (346, 13, 0),
        (249, 14, 0),
        (334, 15, 0),
    ]


def test_a_captain_who_was_replaced_is_doubled_again() -> None:
    """Never recorded, so the captaincy is moved here to a starter who was replaced."""
    body = json.loads(recorded(TWO_SUBSTITUTIONS))
    for pick in body["picks"]:
        pick["is_captain"] = pick["element"] == 112
        if pick["position"] <= 11:
            pick["multiplier"] = 2 if pick["is_vice_captain"] else 1
    lineup = deadline_lineup(EntryPicksResponse.model_validate(body), POSITIONS)
    doubled = [(pick.element, pick.position) for pick in lineup if pick.multiplier == 2]
    assert doubled == [(112, 5)]
    assert sum(pick.multiplier for pick in lineup) == 12


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"element": 1}, id="a player twice"),
        pytest.param({"position": 14}, id="a slot twice"),
        pytest.param({"position": 16}, id="a slot that does not exist"),
        pytest.param({"multiplier": 4}, id="multiplier too high"),
        pytest.param({"multiplier": -1}, id="multiplier too low"),
    ],
)
def test_picks_that_are_not_a_squad_are_refused(changes: dict[str, Any]) -> None:
    body = json.loads(recorded("picks_1_gw15.json"))
    assert (body["picks"][0]["element"], body["picks"][14]["position"]) == (1, 15)
    body["picks"][14] |= changes
    with pytest.raises(RunFailed, match="the picks are not a squad"):
        deadline_lineup(EntryPicksResponse.model_validate(body), POSITIONS)
