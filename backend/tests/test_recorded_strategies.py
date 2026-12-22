"""The strategies on a real entry: recorded FPL responses, GW16 current and GW17 next.

Nothing here is a worked example. Each expectation is counted from the recorded JSON by a second,
separate piece of code.
"""

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest
from test_recorded_league import GAMEWEEK as LEAGUE_GW
from test_recorded_league import LEAGUE_ID, STANDINGS, recorded, squad
from test_recorded_league import PICKS as LEAGUE_PICKS
from test_strategies import IDS, check_pointers, mini_league

from app.config import Settings
from app.metrics import LeagueEntryRow, leader_comparison, league_metrics
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Fixture,
    GameweekPick,
    LeagueEntry,
    Manager,
    ManagerGameweek,
    ManagerTransfer,
    Player,
    PlayerGameweekSnapshot,
    PlayerStatus,
    Position,
    Team,
)
from app.report.facts import SquadFacts, StoredRows, derive_facts
from app.strategies import (
    LeagueContext,
    PlayerView,
    StrategyContext,
    StrategyResultDraft,
    Thresholds,
    run_all,
)

G, GW, ME = 16, 17, 1
NOW = datetime(2026, 12, 22, tzinfo=UTC)
BOOTSTRAP = recorded("bootstrap-static")
FIXTURES = recorded("fixtures")
PICKS = recorded(f"picks_{ME}_gw{G}")
HISTORY = recorded(f"entry_{ME}_history")
ELEMENTS = {element["id"]: element for element in BOOTSTRAP["elements"]}


def stored_rows() -> StoredRows:
    """What ingestion would store. The recordings carry no fetch time, so `NOW` stands in."""
    week = next(row for row in HISTORY["current"] if row["event"] == G)
    numbers = ManagerGameweek(
        manager_id=ME,
        gameweek=G,
        **{
            name: week[name]
            for name in ("points", "total_points", "rank", "overall_rank", "bank", "value")
        },
        event_transfers=week["event_transfers"],
        event_transfers_cost=week["event_transfers_cost"],
        points_on_bench=week["points_on_bench"],
    )
    return StoredRows(
        manager=Manager(
            id=ME,
            entry_name="Recorded entry",
            player_name="Recorded manager",
            is_me=True,
            started_event=recorded(f"entry_{ME}")["started_event"],
            updated_at=NOW,
        ),
        manager_gameweek=numbers,
        squad_gameweek=numbers,
        picks=[
            GameweekPick(
                manager_id=ME,
                gameweek=G,
                element_id=pick["element"],
                position=pick["position"],
                multiplier=pick["multiplier"],
                is_captain=pick["is_captain"],
                is_vice_captain=pick["is_vice_captain"],
            )
            for pick in PICKS["picks"]
        ],
        players={
            row["id"]: Player(
                id=row["id"],
                web_name=row["web_name"],
                first_name=row["first_name"],
                second_name=row["second_name"],
                team_id=row["team"],
                position=Position(row["element_type"]),
                removed=row["removed"],
                updated_at=NOW,
            )
            for row in ELEMENTS.values()
        },
        teams={
            row["id"]: Team(
                id=row["id"], name=row["name"], short_name=row["short_name"], updated_at=NOW
            )
            for row in BOOTSTRAP["teams"]
        },
        snapshots={row["id"]: snapshot(row) for row in ELEMENTS.values()},
        fixtures=[
            Fixture(
                id=row["id"],
                gameweek=row["event"],
                kickoff_time=row["kickoff_time"] and datetime.fromisoformat(row["kickoff_time"]),
                team_h_id=row["team_h"],
                team_a_id=row["team_a"],
                team_h_difficulty=row["team_h_difficulty"],
                team_a_difficulty=row["team_a_difficulty"],
                started=row["started"],
                finished=row["finished"],
                updated_at=NOW,
            )
            for row in FIXTURES
        ],
        chip_windows=[
            ChipWindow(
                id=row["id"],
                name=ChipName(row["name"]),
                number=row["number"],
                start_event=row["start_event"],
                stop_event=row["stop_event"],
            )
            for row in BOOTSTRAP["chips"]
        ],
        chip_plays=[
            ChipPlay(
                manager_id=ME, name=ChipName(row["name"]), gameweek=row["event"], played_at=NOW
            )
            for row in HISTORY["chips"]
        ],
        transfers=[
            ManagerTransfer(
                manager_id=ME,
                time=datetime.fromisoformat(row["time"]),
                gameweek=row["event"],
                element_in_id=row["element_in"],
                element_in_cost=row["element_in_cost"],
                element_out_id=row["element_out"],
                element_out_cost=row["element_out_cost"],
            )
            for row in recorded(f"entry_{ME}_transfers")
        ],
        picks_fetched_at=NOW,
    )


def snapshot(row: dict[str, Any]) -> PlayerGameweekSnapshot:
    decimals = ("form", "selected_by_percent", "ep_next", "points_per_game")
    copied = (
        "now_cost",
        "cost_change_event",
        "cost_change_start",
        "total_points",
        "minutes",
        "chance_of_playing_next_round",
        "news",
        "transfers_in_event",
        "transfers_out_event",
    )
    return PlayerGameweekSnapshot(
        player_id=row["id"],
        gameweek=GW,
        status=PlayerStatus(row["status"]),
        captured_at=NOW,
        **{name: row[name] and Decimal(row[name]) for name in decimals},
        **{name: row[name] for name in copied},
    )


@pytest.fixture(scope="module")
def context() -> StrategyContext:
    rows = stored_rows()
    settings = Settings.model_construct()  # the defaults, whatever the environment says
    squad: SquadFacts = derive_facts(rows, GW, tough_run_fdr=settings.tough_run_fdr)
    return StrategyContext(
        gameweek=GW,
        squad_as_of_gameweek=G,
        squad_from_gameweek=squad.squad_from_gameweek,
        squad=squad,
        players=[
            PlayerView(
                element_id=player.id,
                web_name=player.web_name,
                team_id=player.team_id,
                team_short_name=rows.teams[player.team_id].short_name,
                position=player.position,
                removed=player.removed,
                snapshot=rows.snapshots[player.id],
            )
            for player in rows.players.values()
        ],
        teams=list(rows.teams.values()),
        fixtures=rows.fixtures,
        chip_windows=rows.chip_windows,
        chip_plays=rows.chip_plays,
        leagues=[],
        league=None,
        thresholds=Thresholds.from_settings(settings),
    )


@pytest.fixture(scope="module")
def drafts(context: StrategyContext) -> dict[str, StrategyResultDraft]:
    return {draft.strategy_id: draft for draft in run_all(context)}


def facts(drafts: dict[str, StrategyResultDraft], strategy_id: str) -> dict[str, Any]:
    return drafts[strategy_id].facts.model_dump(mode="json")


def test_every_strategy_gives_facts_and_a_verdict(drafts: dict[str, StrategyResultDraft]) -> None:
    assert list(drafts) == IDS
    for draft in drafts.values():
        check_pointers(draft.facts, draft.verdict)
        stored = json.loads(json.dumps(draft.facts.model_dump(mode="json")))
        assert type(draft.facts).model_validate(stored) == draft.facts


def test_ownership_splits_match_the_recorded_players(
    drafts: dict[str, StrategyResultDraft],
) -> None:
    mine = {pick["element"] for pick in PICKS["picks"]}
    ownership = {id_: float(row["selected_by_percent"]) for id_, row in ELEMENTS.items()}
    popular = {
        id_
        for id_, share in ownership.items()
        if share >= 25 and not ELEMENTS[id_]["removed"] and ELEMENTS[id_]["status"] not in "un"
    }
    template = facts(drafts, "template")
    assert popular
    assert {row["element_id"] for row in template["owned"]} == popular & mine
    assert {row["element_id"] for row in template["lacking"]} == popular - mine

    rows = facts(drafts, "differentials")["players"]
    assert {row["element_id"] for row in rows} == {id_ for id_ in mine if ownership[id_] <= 5}


def test_swings_match_the_recorded_fixtures(drafts: dict[str, StrategyResultDraft]) -> None:
    def average(team: int, first: int, last: int) -> Fraction:
        fdrs = [
            row[f"team_{side}_difficulty"]
            for row in FIXTURES
            for side in "ha"
            if row["event"] in range(first, last + 1) and row[f"team_{side}"] == team
        ]
        return Fraction(sum(fdrs), len(fdrs))

    changes = {
        team["id"]: average(team["id"], 17, 21) - average(team["id"], 12, 16)
        for team in BOOTSTRAP["teams"]
    }
    swings = facts(drafts, "fixture_swings")
    assert swings["teams_evaluated"] == 20
    assert {row["team_id"] for row in swings["swings"]} == {
        team for team, change in changes.items() if abs(change) >= Fraction(995, 1000)
    }
    for row in swings["swings"]:
        assert abs(Fraction(row["delta"]) - changes[row["team_id"]]) <= Fraction(1, 200)


def test_captain_order_matches_fpls_expected_points(
    drafts: dict[str, StrategyResultDraft],
) -> None:
    playing = [
        pick["element"]
        for pick in PICKS["picks"]
        if pick["position"] <= 11 and ELEMENTS[pick["element"]]["status"] in "ad"
    ]
    captaincy = facts(drafts, "captaincy")
    assert {row["element_id"] for row in captaincy["options"]} == set(playing)
    points = [float(row["ep_next"]) for row in captaincy["options"]]
    assert points == sorted((float(ELEMENTS[id_]["ep_next"]) for id_ in playing), reverse=True)
    captain = next(pick["element"] for pick in PICKS["picks"] if pick["is_captain"])
    assert captaincy["captain"]["element_id"] == captain


def test_chips_match_the_recorded_history(
    context: StrategyContext, drafts: dict[str, StrategyResultDraft]
) -> None:
    played = {row["name"] for row in HISTORY["chips"] if row["event"] <= 19}
    chips = facts(drafts, "chips")
    names = {row["name"] for row in chips["chips_available"]}
    assert names == {"wildcard", "freehit", "bboost", "3xc"} - played
    assert names == {str(name) for name in context.squad.chips_available}


@pytest.fixture(scope="module")
def tactics(context: StrategyContext) -> StrategyResultDraft:
    """Mini-league tactics in the recorded league of 80 entries, whose picks are from GW15."""
    entries = [
        LeagueEntry(
            league_id=LEAGUE_ID,
            manager_id=row["entry"],
            gameweek=LEAGUE_GW,
            **{name: row[name] for name in ("rank", "last_rank", "total", "event_total")},
        )
        for row in STANDINGS
    ]
    picks = [row for manager, slots in LEAGUE_PICKS.items() for row in squad(manager, slots)]
    standings = [
        LeagueEntryRow(manager_id=entry.manager_id, rank=entry.rank, total=entry.total)
        for entry in entries
    ]
    league = LeagueContext(
        league=mini_league(LEAGUE_ID),
        entries=entries,
        metrics=league_metrics(LEAGUE_ID, LEAGUE_GW, picks, ME, list(LEAGUE_PICKS), NOW),
        comparison=leader_comparison(picks, standings, ME),
    )
    week = {
        "gameweek": LEAGUE_GW + 1,
        "squad_as_of_gameweek": LEAGUE_GW,
        "squad_from_gameweek": LEAGUE_GW,
    }
    return run_all(replace(context, leagues=[league], **week))[-1]


def test_mini_league_gap_matches_the_recorded_standings(tactics: StrategyResultDraft) -> None:
    [leader] = [row for row in STANDINGS if row["rank"] == 1]
    [mine] = [row for row in STANDINGS if row["entry"] == ME]
    gap, left = leader["total"] - mine["total"], 38 - 15
    facts = tactics.facts.model_dump(mode="json")
    check_pointers(tactics.facts, tactics.verdict)
    assert (tactics.strategy_id, tactics.league_id) == ("minileague", LEAGUE_ID)
    assert (facts["leader_manager_id"], facts["leader_total"]) == (leader["entry"], leader["total"])
    assert (facts["my_rank"], facts["my_total"]) == (mine["rank"], mine["total"])
    assert (facts["gap"], facts["gameweeks_remaining"]) == (gap, left)
    assert abs(Fraction(facts["points_per_gw_needed"]) - Fraction(gap, left)) <= Fraction(1, 200)
    assert (facts["league_status"], facts["n_entries"], facts["expected_entries"]) == (
        "complete",
        80,
        80,
    )
    chasing = Fraction(facts["points_per_gw_needed"]) >= 2
    assert tactics.verdict.outcome == ("consider_action" if chasing else "on_track")
    assert f"{gap} points behind the leader of league {LEAGUE_ID}" in tactics.verdict.summary


def test_mini_league_rows_match_the_recorded_picks(tactics: StrategyResultDraft) -> None:
    total: Counter[int] = Counter()
    playing: Counter[int] = Counter()
    for slots in LEAGUE_PICKS.values():
        for element, multiplier in slots:
            total[element] += multiplier
            playing[element] += multiplier > 0
    leader = next(row["entry"] for row in STANDINGS if row["rank"] == 1)
    mine, theirs = ({e: m for e, m in LEAGUE_PICKS[manager]} for manager in (ME, leader))
    exposure = {
        element: 100 * mine.get(element, 0) - Fraction(100 * count, 80)
        for element, count in total.items()
    }
    threats = sorted(total, key=lambda element: (exposure[element], -total[element], element))[:3]
    delta = {element: mine.get(element, 0) - theirs.get(element, 0) for element in {*mine, *theirs}}
    swings = sorted(filter(delta.get, delta), key=lambda element: (-abs(delta[element]), element))

    facts = tactics.facts.model_dump(mode="json")
    assert [row["element_id"] for row in facts["rank_threats"]] == threats
    for row in facts["rank_threats"]:
        element = row["element_id"]
        assert row["web_name"] == ELEMENTS[element]["web_name"]
        assert row["my_multiplier"] == mine.get(element, 0)
        for field, exact in (
            ("net_exposure_pp", exposure[element]),
            ("ml_eo_pct", Fraction(100 * total[element], 80)),
            ("ml_own_pct", Fraction(100 * playing[element], 80)),
        ):
            assert abs(Fraction(row[field]) - exact) <= Fraction(1, 200)
    assert facts["differentials_vs_leader"] == [
        {
            "element_id": element,
            "web_name": ELEMENTS[element]["web_name"],
            "my_multiplier": mine.get(element, 0),
            "rival_multiplier": theirs.get(element, 0),
        }
        for element in swings[:3]
    ]
