"""Mini-league tactics, checked against the worked examples of the strategy design.

INVENTED DATA: league 9001, its managers, totals, picks and metric rows are made up, and so is every
variant built here. Only the players' names are real. `test_recorded_strategies` runs the same
strategy on a recorded league.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from test_strategies import (
    ALYSSON,
    FETCHED,
    GW,
    HAALAND,
    HEADER,
    ISAK,
    KONSA,
    G,
    context,
    default_settings,  # noqa: F401  (an autouse fixture)
    dump,
    judge,
    mini_league,
    refs,
    squad,
    thresholds,
)

from app.metrics import DifferentialRow, LeaderComparison, LeagueAssetMetric, LeagueMetrics
from app.models import LeagueEntry
from app.strategies import LeagueContext, Verdict, get_strategy, run_all
from app.strategies.minileague import MiniLeagueFacts

LEAGUE_ID, RIVAL, ME = 9001, 8001, 8002
UNKNOWN = 999_999  # an element without a player view

GAP_REFS = [
    "/league_id",
    "/gap",
    "/gameweeks_remaining",
    "/points_per_gw_needed",
    "/chase_threshold",
    "/lead_over_second",
]
THREAT_FIELDS = ["web_name", "net_exposure_pp"]
DIFFERENTIAL_FIELDS = ["web_name", "my_multiplier", "rival_multiplier"]


def threat(element_id: int, owners: int, exposure: str) -> LeagueAssetMetric:
    """An asset I lack, owned by `owners` of the 13 entries with multiplier 1 each."""
    share = Decimal(exposure.removeprefix("-"))
    return LeagueAssetMetric(
        element_id=element_id,
        owners_count=owners,
        ml_own_pct=share,
        sum_multiplier=owners,
        ml_eo_pct=share,
        my_multiplier=0,
        net_exposure_pp=Decimal(exposure),
    )


THREATS = [threat(ISAK, 5, "-38.46"), threat(KONSA, 4, "-30.77")]
DIFFERENTIALS = [(ALYSSON, 1, 0), (HAALAND, 2, 1)]


def invented_league(
    totals: Mapping[int, int],
    *,
    threats: Sequence[LeagueAssetMetric] = THREATS,
    differentials: Sequence[tuple[int, int, int]] = DIFFERENTIALS,
    n_entries: int = 13,
    league_id: int = LEAGUE_ID,
) -> LeagueContext:
    """Invented league 9001 of 13 entries, `totals` in rank order.

    The design gives the totals of the top two only, so the other entries have no standings row.
    """
    entries = [
        LeagueEntry(
            league_id=league_id,
            manager_id=manager_id,
            gameweek=G,
            rank=rank,
            last_rank=rank,
            total=total,
            event_total=0,
        )
        for rank, (manager_id, total) in enumerate(totals.items(), start=1)
    ]
    leader, second = entries[:2]
    i_lead = leader.manager_id == ME
    return LeagueContext(
        league=mini_league(league_id),
        entries=entries[::-1],  # stored rows have no order
        metrics=LeagueMetrics(
            league_id=league_id,
            gameweek=G,
            status="complete" if n_entries == 13 else "partial",
            n_entries=n_entries,
            expected_entries=13,
            missing_entry_ids=list(range(8013, 8013 + 13 - n_entries)),
            assets=list(threats),
            rank_threat=list(threats),
            computed_at=FETCHED,
        ),
        comparison=LeaderComparison(
            rival_manager_id=second.manager_id if i_lead else leader.manager_id,
            compared_against="second" if i_lead else "leader",
            rows=[
                DifferentialRow(
                    element_id=element_id,
                    my_multiplier=mine,
                    rival_multiplier=theirs,
                    delta=mine - theirs,
                )
                for element_id, mine, theirs in differentials
            ],
        ),
    )


def tactics(league: LeagueContext, **changes: str) -> tuple[Any, Verdict]:
    ctx = context(squad=squad(manager_id=ME), leagues=[league], thresholds=thresholds(**changes))
    return judge("minileague", ctx.scoped(league))


CASE_A = {RIVAL: 760, ME: 720}
CASE_B = {RIVAL: 772, ME: 720}
LEADING = {ME: 760, RIVAL: 749}

CASE_A_FACTS = {
    "strategy_id": "minileague",
    **HEADER,
    "league_id": LEAGUE_ID,
    "league_status": "complete",
    "n_entries": 13,
    "expected_entries": 13,
    "my_manager_id": ME,
    "my_rank": 2,
    "my_total": 720,
    "leader_manager_id": RIVAL,
    "leader_total": 760,
    "i_am_leader": False,
    "gap": 40,
    "lead_over_second": None,
    "gameweeks_remaining": 26,
    "points_per_gw_needed": "1.54",
    "chase_threshold": "2.0",
    "compared_against": "leader",
    "rank_threats": [
        {
            "element_id": ISAK,
            "web_name": "Isak",
            "ml_own_pct": "38.46",
            "ml_eo_pct": "38.46",
            "net_exposure_pp": "-38.46",
            "my_multiplier": 0,
        },
        {
            "element_id": KONSA,
            "web_name": "Konsa",
            "ml_own_pct": "30.77",
            "ml_eo_pct": "30.77",
            "net_exposure_pp": "-30.77",
            "my_multiplier": 0,
        },
    ],
    "differentials_vs_leader": [
        {"element_id": ALYSSON, "web_name": "Alysson", "my_multiplier": 1, "rival_multiplier": 0},
        {"element_id": HAALAND, "web_name": "Haaland", "my_multiplier": 2, "rival_multiplier": 1},
    ],
    "rival_free_hits": None,
}
THREAT_SENTENCE = " Biggest rank threats: Isak (net exposure -38.46), Konsa (net exposure -30.77)."
DIFFERENTIAL_SENTENCE = (
    " Differentials against the leader: Alysson (you 1, rival 0), Haaland (you 2, rival 1)."
)
CASE_A_GAP = (
    "You are 40 points behind the leader of league 9001 with 26 gameweeks left, so you need 1.54 "
    "points per gameweek, below the 2.0 chase threshold: cover rival threats."
)
CASE_B_GAP = (
    "You are 52 points behind the leader of league 9001 with 26 gameweeks left, so you need 2.00 "
    "points per gameweek, at or above the 2.0 chase threshold: take differential risk."
)


def test_case_a_covers_rival_threats() -> None:
    facts, verdict = tactics(invented_league(CASE_A))
    assert dump(facts) == CASE_A_FACTS
    assert dump(verdict) == {
        "strategy_id": "minileague",
        "outcome": "on_track",
        "summary": CASE_A_GAP + THREAT_SENTENCE,
        "fact_refs": refs(*GAP_REFS, rows={"rank_threats": (2, THREAT_FIELDS)}),
    }


def test_case_b_takes_differential_risk() -> None:
    facts, verdict = tactics(invented_league(CASE_B))
    assert dump(facts) == {
        **CASE_A_FACTS,
        "leader_total": 772,
        "gap": 52,
        "points_per_gw_needed": "2.00",
    }
    assert dump(verdict) == {
        "strategy_id": "minileague",
        "outcome": "consider_action",
        "summary": CASE_B_GAP + DIFFERENTIAL_SENTENCE,
        "fact_refs": refs(*GAP_REFS, rows={"differentials_vs_leader": (2, DIFFERENTIAL_FIELDS)}),
    }


@pytest.mark.parametrize(
    ("gap", "needed", "outcome"), [(51, "1.96", "on_track"), (52, "2.00", "consider_action")]
)
def test_the_chase_threshold_is_inclusive(gap: int, needed: str, outcome: str) -> None:
    facts, verdict = tactics(invented_league({RIVAL: 720 + gap, ME: 720}))
    assert (facts.points_per_gw_needed, verdict.outcome) == (needed, outcome)


def test_a_chase_threshold_change_flips_the_verdict() -> None:
    _, verdict = tactics(invented_league(CASE_A), minileague_chase_pts_per_gw="1.5")
    assert verdict.outcome == "consider_action"
    assert verdict.summary == (
        "You are 40 points behind the leader of league 9001 with 26 gameweeks left, so you need "
        "1.54 points per gameweek, at or above the 1.5 chase threshold: take differential risk."
        + DIFFERENTIAL_SENTENCE
    )


def test_leading_the_league() -> None:
    facts, verdict = tactics(invented_league(LEADING))
    assert dump(facts) == {
        **CASE_A_FACTS,
        "my_rank": 1,
        "my_total": 760,
        "leader_manager_id": ME,
        "i_am_leader": True,
        "gap": 0,
        "lead_over_second": 11,
        "points_per_gw_needed": "0.00",
        "compared_against": "second",
    }
    assert verdict.outcome == "on_track"
    assert verdict.summary == (
        "You lead league 9001 by 11 points with 26 gameweeks left: cover rival threats."
        + THREAT_SENTENCE
    )
    assert verdict.fact_refs == refs(*GAP_REFS, rows={"rank_threats": (2, THREAT_FIELDS)})


def test_a_leader_never_chases() -> None:
    """At a threshold of 0 even the leader's gap of 0 reaches it, so only the lead decides."""
    facts, verdict = tactics(invented_league(LEADING), minileague_chase_pts_per_gw="0")
    assert (facts.points_per_gw_needed, facts.chase_threshold) == ("0.00", "0.0")
    assert verdict.outcome == "on_track"
    assert verdict.summary.startswith("You lead league 9001 by 11 points")


@pytest.mark.parametrize(
    ("other", "i_lead", "lead", "against", "text"),
    [
        (8003, True, 0, "second", "You lead league 9001 by 0 points with"),
        (8001, False, None, "leader", "You are 0 points behind the leader of league 9001 with"),
    ],
)
def test_level_at_the_top_the_lower_manager_id_leads(
    other: int, i_lead: bool, lead: int | None, against: str, text: str
) -> None:
    league = invented_league(dict.fromkeys(sorted([ME, other]), 760))
    for entry in league.entries:
        entry.rank = 1
    facts, verdict = tactics(league)
    assert (facts.i_am_leader, facts.gap, facts.lead_over_second) == (i_lead, 0, lead)
    assert (facts.leader_manager_id, facts.compared_against) == (min(ME, other), against)
    assert verdict.outcome == "on_track"
    assert verdict.summary.startswith(text)


def test_the_only_entry_leads_without_a_rival() -> None:
    entry = LeagueEntry(
        league_id=LEAGUE_ID,
        manager_id=ME,
        gameweek=G,
        rank=1,
        last_rank=1,
        total=760,
        event_total=0,
    )
    alone = LeagueContext(league=mini_league(LEAGUE_ID), entries=[entry])
    facts, verdict = tactics(alone)
    assert (facts.i_am_leader, facts.leader_manager_id, facts.gap) == (True, ME, 0)
    assert (facts.lead_over_second, facts.compared_against) == (None, None)
    assert verdict.outcome == "on_track"
    assert verdict.summary == ("You lead league 9001 with 26 gameweeks left: cover rival threats.")
    assert verdict.fact_refs == GAP_REFS


def test_a_partial_league_says_so() -> None:
    facts, verdict = tactics(invented_league(CASE_A, n_entries=12))
    assert (facts.league_status, facts.n_entries, facts.expected_entries) == ("partial", 12, 13)
    assert verdict.summary == (
        f"{CASE_A_GAP}{THREAT_SENTENCE} Computed over 12 of 13 entries (partial)."
    )
    assert verdict.fact_refs == [
        *refs(*GAP_REFS, rows={"rank_threats": (2, THREAT_FIELDS)}),
        "/n_entries",
        "/expected_entries",
    ]


@pytest.mark.parametrize(("totals", "gap_text"), [(CASE_A, CASE_A_GAP), (CASE_B, CASE_B_GAP)])
def test_without_rows_only_the_gap_is_told(totals: Mapping[int, int], gap_text: str) -> None:
    _, verdict = tactics(invented_league(totals, threats=[], differentials=[]))
    assert (verdict.summary, verdict.fact_refs) == (gap_text, GAP_REFS)


def test_the_gap_does_not_need_metrics() -> None:
    entries = invented_league(CASE_A).entries
    facts, verdict = tactics(LeagueContext(league=mini_league(LEAGUE_ID), entries=entries))
    assert dump(facts) == {
        **CASE_A_FACTS,
        "league_status": None,
        "n_entries": None,
        "expected_entries": None,
        "rank_threats": [],
        "differentials_vs_leader": [],
    }
    assert verdict.summary == CASE_A_GAP


def test_three_rows_are_cited_in_the_order_of_the_metrics() -> None:
    """An asset without a player view has no name to show, so the next one takes its place."""
    elements = [HAALAND, UNKNOWN, KONSA, ALYSSON, ISAK]
    league = invented_league(
        CASE_A,
        threats=[threat(element_id, 1, "-7.69") for element_id in elements],
        differentials=[(element_id, 1, 0) for element_id in elements],
    )
    facts, _ = tactics(league)
    for rows in (facts.rank_threats, facts.differentials_vs_leader):
        assert [row.element_id for row in rows] == [HAALAND, KONSA, ALYSSON]


def test_stored_facts_give_the_same_verdict() -> None:
    facts, verdict = tactics(invented_league(CASE_A))
    stored = MiniLeagueFacts.model_validate(dump(facts))
    assert get_strategy("minileague").verdict(stored) == verdict
    with pytest.raises(ValidationError):
        MiniLeagueFacts.model_validate({**dump(facts), "extra": 1})


def test_a_missing_standings_row_of_mine_is_an_error() -> None:
    with pytest.raises(ValueError, match=f"manager {ME} is not in the standings"):
        tactics(invented_league({RIVAL: 760, 8003: 700}))


def test_run_all_gives_one_result_per_league_by_id() -> None:
    """The worked squad's own manager, 1, is second in both invented leagues."""
    leagues = [invented_league({RIVAL: 760, 1: 720}, league_id=id_) for id_ in (9002, 9001)]
    drafts = run_all(context(leagues=leagues))[5:]
    assert [(draft.strategy_id, draft.league_id) for draft in drafts] == [
        ("minileague", 9001),
        ("minileague", 9002),
    ]
    assert [dump(draft.facts)["league_id"] for draft in drafts] == [9001, 9002]
    assert {draft.facts.gameweek for draft in drafts} == {GW}
