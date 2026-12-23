"""The strategies on the worked squad, checked against the worked examples of the strategy design.

Mini-league tactics has no league here, so it says so; `test_strategy_minileague` gives it some.

Real data: every player, fixture, team and chip window (FPL responses fetched 2026-11-29) and the
values of the 15 squad players. Constructed: the squad itself and its manager. Every variant built
below, and every league, is a test construction, not FPL data.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import app.strategies as strategies
from app.config import Settings
from app.metrics import LeagueAssetMetric, LeagueMetrics
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Fixture,
    LeagueEligibility,
    MiniLeague,
    PlayerGameweekSnapshot,
    PlayerStatus,
    Position,
    Team,
)
from app.report.facts import SquadFacts, _next_three, report_counts
from app.strategies import (
    REGISTRY,
    DataNeed,
    LeagueContext,
    NeedsDataFacts,
    PlayerView,
    StrategyContext,
    StrategyFacts,
    Thresholds,
    Verdict,
    VerdictOutcome,
    get_strategy,
    run_all,
)
from app.strategies._common import CHIP_NAMES, INELIGIBLE_REASONS, fdr_values
from app.strategies.captaincy import CaptaincyFacts, IneligibleReason
from app.strategies.chips import ChipsFacts
from app.strategies.differentials import DifferentialsFacts
from app.strategies.fixture_swings import FixtureSwingsFacts
from app.strategies.template import TemplateFacts

FIXTURES_DIR = Path(__file__).parent / "fixtures"
REFERENCE = json.loads((FIXTURES_DIR / "strategies/reference_gw13.json").read_text("utf-8"))
SQUAD_PLAYERS: dict[str, dict[str, Any]] = json.loads(
    (FIXTURES_DIR / "report/squad_facts_worked_example.json").read_text("utf-8")
)["players"]
HOLDINGS = json.loads((FIXTURES_DIR / "report/holdings_worked_example.json").read_text("utf-8"))

G, GW = 12, 13
FETCHED = datetime(2026, 11, 29, 19, 50, tzinfo=UTC)
IDS = ["template", "differentials", "fixture_swings", "captaincy", "chips", "minileague"]
HEADER = {"gameweek": GW, "squad_as_of_gameweek": G, "squad_from_gameweek": G}

RAYA, DE_CUYPER, ROBERTSON, BRANTHWAITE, VUSKOVIC, ROGERS = 1, 115, 502, 230, 504, 40
ALYSSON, TAVERNIER, RICE, RUDONI, HAALAND, VERBRUGGEN = 52, 68, 13, 183, 411, 109
TARKOWSKI, JOAO_PEDRO, KONSA, GROSS, ISAK = 229, 165, 31, 124, 379
COV = 7

# --- The worked context ---


def views() -> list[PlayerView]:
    short_names = dict(REFERENCE["teams"])
    rows = []
    for values in REFERENCE["players"]:
        player = dict(zip(REFERENCE["player_columns"], values, strict=True))
        rows.append(
            PlayerView(
                element_id=player["id"],
                web_name=player["web_name"],
                team_id=player["team"],
                team_short_name=short_names[player["team"]],
                position=Position(player["element_type"]),
                removed=player["removed"],
                snapshot=PlayerGameweekSnapshot(
                    player_id=player["id"],
                    gameweek=GW,
                    form=Decimal(player["form"]),
                    selected_by_percent=Decimal(player["selected_by_percent"]),
                    ep_next=player["ep_next"] and Decimal(player["ep_next"]),
                    status=PlayerStatus(player["status"]),
                    chance_of_playing_next_round=player["chance_of_playing_next_round"],
                    captured_at=FETCHED,
                    # Required columns no strategy reads.
                    now_cost=0,
                    cost_change_event=0,
                    cost_change_start=0,
                    points_per_game=Decimal("0.0"),
                    total_points=0,
                    minutes=0,
                    news="",
                    transfers_in_event=0,
                    transfers_out_event=0,
                ),
            )
        )
    return rows


def fixtures() -> list[Fixture]:
    return [fixture(fixture_id, *values) for fixture_id, *values in REFERENCE["fixtures"]]


def fixture(
    fixture_id: int, gameweek: int | None, home: int, away: int, home_fdr: int, away_fdr: int
) -> Fixture:
    return Fixture(
        id=fixture_id,
        gameweek=gameweek,
        team_h_id=home,
        team_a_id=away,
        team_h_difficulty=home_fdr,
        team_a_difficulty=away_fdr,
        started=False,
        finished=False,
        updated_at=FETCHED,
    )


def squad(changes: Mapping[int, Mapping[str, Any]] | None = None, **fields: Any) -> SquadFacts:
    """The worked squad. The manager-level numbers are the report design's synthetic input."""
    changes = changes or {}
    return SquadFacts.model_validate(
        {
            **HEADER,
            "manager_id": 1,
            "bank": 5,
            "squad_value": 1000,
            "overall_rank": 100000,
            "chips_available": ["wildcard", "freehit", "bboost", "3xc"],
            "players": {
                key: {**player, **changes.get(int(key), {})}
                for key, player in SQUAD_PLAYERS.items()
            },
            "flags": [],
            "source": dict.fromkeys(
                ("bootstrap_fetched_at", "fixtures_fetched_at", "picks_fetched_at"), FETCHED
            ),
            **HOLDINGS,
            **fields,
        }
    )


def thresholds(**changes: str) -> Thresholds:
    values = {name: Decimal(value) for name, value in changes.items()}
    return replace(Thresholds.from_settings(Settings()), **values)


@pytest.fixture(autouse=True)
def default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(f"DELTAXI_{name.upper()}", raising=False)


def context(**changes: Any) -> StrategyContext:
    values: dict[str, Any] = {
        "gameweek": GW,
        "squad_as_of_gameweek": G,
        "squad_from_gameweek": G,
        "squad": squad(),
        "players": views(),
        "teams": [
            Team(id=team_id, name=short, short_name=short, updated_at=FETCHED)
            for team_id, short in REFERENCE["teams"]
        ],
        "fixtures": fixtures(),
        "chip_windows": [
            ChipWindow(**{**chip, "name": ChipName(chip["name"])}) for chip in REFERENCE["chips"]
        ],
        "chip_plays": [],  # the design's stated assumption: no chip played yet
        "leagues": [],
        "league": None,
        "thresholds": thresholds(),
        **changes,
    }
    return StrategyContext(**values)


def judge(strategy_id: str, ctx: StrategyContext | None = None) -> tuple[Any, Verdict]:
    strategy = get_strategy(strategy_id)
    facts = strategy.detect(ctx or context())
    verdict = strategy.verdict(facts)
    check_pointers(facts, verdict)
    return facts, verdict


def dump(model: StrategyFacts | Verdict) -> dict[str, Any]:
    return model.model_dump(mode="json")


def refs(*pointers: str, rows: Mapping[str, tuple[int, Sequence[str]]] | None = None) -> list[str]:
    """`pointers`, then `/{list}/{index}/{field}` for every row and field."""
    listed = [
        f"/{name}/{index}/{field}"
        for name, (count, fields) in (rows or {}).items()
        for index in range(count)
        for field in fields
    ]
    return [*pointers, *listed]


def resolve(document: Any, pointer: str) -> Any:
    assert pointer.startswith("/")
    for part in pointer[1:].split("/"):
        document = document[int(part)] if isinstance(document, list) else document[part]
    return document


# A chip is named as the web names it. These are the design's words, not the tested code's.
CHIP_WORDS = {
    "wildcard": "Wildcard",
    "freehit": "Free hit",
    "bboost": "Bench boost",
    "3xc": "Triple captain",
}
# Why my captain is not an option, as the web says it. A blank gameweek is named.
REASON_WORDS = {
    "bench": "on your bench",
    "status_i": "injured",
    "status_s": "suspended",
    "status_u": "unavailable",
    "status_n": "not in their team\u2019s squad list",
    "blank": f"without a fixture in gameweek {GW}",
}
# Any snake_case name, the raw chip codes, and what the refresh job calls its work.
INTERNAL_WORDS = re.compile(r"\b(?:[^\W_]+(?:_[^\W_]+)+|3xc|bboost|freehit|wildcard|ingest\w*)\b")


def check_pointers(facts: StrategyFacts, verdict: Verdict) -> None:
    """Every pointer resolves, and the summary's numbers and names are all behind one.

    A chip's display name is accepted only as the mapped form of its cited `name` or `chip` leaf,
    and the words of a reason only as that of the cited `ineligible_reason`. The rivals who played
    Free Hit are the sum of the two cited counts, which is no leaf itself.
    """
    assert not INTERNAL_WORDS.findall(verdict.summary), verdict.summary
    document = dump(facts)
    leaves: set[str] = set()
    for pointer in verdict.fact_refs:
        value = resolve(document, pointer)
        if re.fullmatch(r"/chips_available/\d+/name|.*/rival_free_hits/chip", pointer):
            value = CHIP_WORDS[value]
        elif pointer == "/captain/ineligible_reason" and value is not None:
            value = REASON_WORDS[value]
        leaves |= {str(leaf) for leaf in (value if isinstance(value, list) else [value])}
        if pointer.endswith("/earlier_squads"):
            other = pointer.replace("/earlier_squads", "/free_hit_squads")
            assert other in verdict.fact_refs
            leaves.add(str(value + resolve(document, other)))
    assert len(verdict.fact_refs) == len(set(verdict.fact_refs))

    text = verdict.summary.replace("GW", "GW ")
    for name in sorted((leaf for leaf in leaves if re.search("[A-Za-z]", leaf)), key=len)[::-1]:
        text = text.replace(name, "")
    numbers = re.findall(r"(?<!\w)-?\d+(?:\.\d+)?", text)
    assert set(numbers) <= leaves, verdict.summary
    mapped = [*CHIP_WORDS.values(), *REASON_WORDS.values()]
    assert not [words for words in mapped if words in text], verdict.summary
    words = set(re.findall(r"[\w.'-]+", text))
    assert not words & {row[1] for row in REFERENCE["players"] if len(row[1]) > 3}


# --- Template players ---

# element, name, team, position, selected_by_percent, status, slot
TEMPLATE_POOL = """
411 Haaland MCI FWD 75.4 a 11
40 Rogers CHE MID 54.0 a 6
115 De_Cuyper BHA DEF 51.2 a 2
124 Groß BHA MID 49.9 a -
8 Calafiori ARS DEF 47.7 a -
1 Raya ARS GKP 42.5 a 1
166 N.Jackson AVL FWD 37.1 a -
68 Tavernier BOU MID 35.0 a 8
379 Isak LIV FWD 29.6 a -
79 Evanilson BOU FWD 29.2 a -
399 Cherki MCI MID 28.6 a -
4 Gabriel ARS DEF 27.1 a -
109 Verbruggen BHA GKP 25.7 a 12
165 João_Pedro CHE FWD 25.7 i 15
31 Konsa ARS DEF 25.1 a -
"""


def template_rows() -> list[dict[str, Any]]:
    rows = []
    for line in TEMPLATE_POOL.split("\n")[1:-1]:
        element, name, team, position, ownership, status, slot = line.split()
        rows.append(
            {
                "element_id": int(element),
                "web_name": name.replace("_", " "),
                "team_short_name": team,
                "position": position,
                "selected_by_percent": ownership,
                "status": status,
                "squad_slot": None if slot == "-" else int(slot),
            }
        )
    return rows


TEMPLATE_FACTS = {
    "strategy_id": "template",
    **HEADER,
    "threshold": "25.0",
    "pool_size": 15,
    "owned_count": 7,
    "lacking_count": 8,
    "owned": [row for row in template_rows() if row["squad_slot"]],
    "lacking": [row for row in template_rows() if not row["squad_slot"]],
    "leagues": [],
}
TEMPLATE_VERDICT = {
    "strategy_id": "template",
    "outcome": "consider_action",
    "summary": "You own 7 of the 15 template players (owned by at least 25.0% of all managers). "
    "You lack 8: Groß (49.9%), Calafiori (47.7%), N.Jackson (37.1%), Isak (29.6%), "
    "Evanilson (29.2%), Cherki (28.6%), Gabriel (27.1%), Konsa (25.1%).",
    "fact_refs": refs(
        "/threshold",
        "/pool_size",
        "/owned_count",
        "/lacking_count",
        rows={"lacking": (8, ["web_name", "selected_by_percent"])},
    ),
}


def test_template_worked_example() -> None:
    ctx = context()
    assert len(ctx.players) == 675
    facts, verdict = judge("template", ctx)
    assert dump(facts) == TEMPLATE_FACTS
    assert dump(verdict) == TEMPLATE_VERDICT


@pytest.mark.parametrize(
    ("threshold", "counts", "konsa"),
    [("25.1", (15, 7, 8), True), ("25.2", (14, 7, 7), False), ("24.8", (16, 7, 9), True)],
)
def test_template_threshold_is_inclusive(
    threshold: str, counts: tuple[int, int, int], konsa: bool
) -> None:
    ctx = context(thresholds=thresholds(template_ownership_pct=threshold))
    facts, _ = judge("template", ctx)
    assert (facts.pool_size, facts.owned_count, facts.lacking_count) == counts
    assert (KONSA in {player.element_id for player in facts.lacking}) is konsa


def test_a_template_threshold_change_flips_the_verdict() -> None:
    facts, verdict = judge(
        "template", context(thresholds=thresholds(template_ownership_pct="26.0"))
    )
    assert (facts.pool_size, facts.owned_count, facts.lacking_count) == (12, 5, 7)
    assert verdict.outcome == VerdictOutcome.consider_action
    assert verdict.summary == (
        "You own 5 of the 12 template players (owned by at least 26.0% of all managers). "
        "You lack 7: Groß (49.9%), Calafiori (47.7%), N.Jackson (37.1%), Isak (29.6%), "
        "Evanilson (29.2%), Cherki (28.6%), Gabriel (27.1%)."
    )

    _, verdict = judge("template", context(thresholds=thresholds(template_ownership_pct="60.0")))
    assert verdict.outcome == VerdictOutcome.on_track
    assert verdict.summary == (
        "You own all 1 template players (owned by at least 60.0% of all managers)."
    )


def test_an_empty_template_pool_is_on_track() -> None:
    facts, verdict = judge("template", context(thresholds=thresholds(template_ownership_pct="99")))
    assert (facts.pool_size, facts.threshold) == (0, "99.0")
    assert verdict.outcome == VerdictOutcome.on_track
    assert (
        verdict.summary
        == "You own all 0 template players (owned by at least 99.0% of all managers)."
    )


@pytest.mark.parametrize(
    ("status", "removed", "in_pool"),
    [
        ("i", False, True),
        ("s", False, True),
        ("d", False, True),
        ("u", False, False),
        ("n", False, False),
        ("a", True, False),
    ],
)
def test_only_players_who_cannot_be_bought_leave_the_pool(
    status: str, removed: bool, in_pool: bool
) -> None:
    """Constructed: the availability of Groß is changed."""
    facts, _ = judge("template", context(players=groß_is(status, removed)))
    assert (GROSS in {player.element_id for player in facts.lacking}) is in_pool
    assert facts.pool_size == 14 + in_pool


def groß_is(status: str, removed: bool) -> list[PlayerView]:
    players = views()
    index = next(i for i, view in enumerate(players) if view.element_id == GROSS)
    players[index] = replace(players[index], removed=removed)
    players[index].snapshot.status = PlayerStatus(status)
    return players


def league(
    league_id: int,
    assets: Mapping[int, tuple[str, str]],
    *,
    n_entries: int = 13,
    expected_entries: int = 13,
) -> LeagueContext:
    """An INVENTED league: ML-Own and ML-EO per element."""
    rows = [
        LeagueAssetMetric(
            element_id=element_id,
            owners_count=0,
            ml_own_pct=Decimal(own),
            sum_multiplier=0,
            ml_eo_pct=Decimal(eo),
            my_multiplier=0,
            net_exposure_pp=Decimal("0.00"),
        )
        for element_id, (own, eo) in assets.items()
    ]
    metrics = LeagueMetrics(
        league_id=league_id,
        gameweek=G,
        status="complete" if n_entries == expected_entries else "partial",
        n_entries=n_entries,
        expected_entries=expected_entries,
        missing_entry_ids=list(range(1, expected_entries - n_entries + 1)),
        assets=rows,
        rank_threat=[],
        computed_at=FETCHED,
    )
    return LeagueContext(league=mini_league(league_id), entries=[], metrics=metrics)


def mini_league(league_id: int) -> MiniLeague:
    return MiniLeague(
        id=league_id,
        name=f"Invented league {league_id}",
        league_type="x",
        size=13,
        eligibility=LeagueEligibility.eligible,
        discovered_at=FETCHED,
    )


def test_template_in_invented_leagues() -> None:
    leagues = [
        league(
            9002,
            # Isak and Konsa tie, so the lower id leads. Alysson is mine; Groß is below the line.
            {
                ISAK: ("38.46", "38.46"),
                KONSA: ("38.46", "38.46"),
                ALYSSON: ("25.00", "25.00"),
                GROSS: ("24.99", "24.99"),
            },
            n_entries=12,
        ),
        LeagueContext(league=mini_league(9003), entries=[]),  # metrics were not computed
        league(9001, {HAALAND: ("100.00", "150.00")}),
    ]
    facts, verdict = judge("template", context(leagues=leagues))
    assert dump(facts)["leagues"] == [
        {
            "league_id": 9001,
            "league_status": "complete",
            "n_entries": 13,
            "expected_entries": 13,
            "threshold": "25.0",
            "pool_size": 1,
            "owned_count": 1,
            "lacking_count": 0,
            "lacking": [],
            "rival_free_hits": None,
        },
        {
            "league_id": 9002,
            "league_status": "partial",
            "n_entries": 12,
            "expected_entries": 13,
            "threshold": "25.0",
            "pool_size": 3,
            "owned_count": 1,
            "lacking_count": 2,
            "lacking": [
                {
                    "element_id": KONSA,
                    "web_name": "Konsa",
                    "team_short_name": "ARS",
                    "ml_own_pct": "38.46",
                    "status": "a",
                },
                {
                    "element_id": ISAK,
                    "web_name": "Isak",
                    "team_short_name": "LIV",
                    "ml_own_pct": "38.46",
                    "status": "a",
                },
            ],
            "rival_free_hits": None,
        },
    ]
    assert verdict.summary == TEMPLATE_VERDICT["summary"] + (
        " League 9001 (ML-Own at least 25.0): you own 1 of 1."
        " League 9002 (ML-Own at least 25.0): you own 1 of 3; you lack Konsa (38.46%), "
        "Isak (38.46%). Computed over 12 of 13 entries (partial)."
    )
    assert verdict.fact_refs == [
        *TEMPLATE_VERDICT["fact_refs"],
        *(f"/leagues/0/{field}" for field in ("league_id", "owned_count", "pool_size")),
        *(f"/leagues/1/{field}" for field in ("league_id", "owned_count", "pool_size")),
        "/leagues/1/lacking/0/web_name",
        "/leagues/1/lacking/0/ml_own_pct",
        "/leagues/1/lacking/1/web_name",
        "/leagues/1/lacking/1/ml_own_pct",
        "/leagues/1/n_entries",
        "/leagues/1/expected_entries",
    ]


def test_lacking_a_player_in_one_league_is_enough_to_act() -> None:
    high = thresholds(template_ownership_pct="60.0")
    complete = league(9001, {HAALAND: ("100.00", "150.00")})
    _, verdict = judge("template", context(thresholds=high, leagues=[complete]))
    assert verdict.outcome == VerdictOutcome.on_track
    lacking = league(9001, {ISAK: ("60.00", "60.00")})
    _, verdict = judge("template", context(thresholds=high, leagues=[lacking]))
    assert verdict.outcome == VerdictOutcome.consider_action


@pytest.mark.parametrize(("status", "removed"), [("u", False), ("n", False), ("a", True)])
def test_a_league_pool_has_the_same_exclusions(status: str, removed: bool) -> None:
    unknown = 999_999  # an asset without a player row: whether he can be bought is not known
    leagues = [league(9001, {GROSS: ("80.00", "80.00"), unknown: ("90.00", "90.00")})]
    facts, _ = judge("template", context(players=groß_is(status, removed), leagues=leagues))
    assert facts.leagues[0].pool_size == 0


# --- Differentials ---


def differential(element_id: int, next3: str, next5: str) -> dict[str, Any]:
    player = SQUAD_PLAYERS[str(element_id)]
    copied = (
        "element_id",
        "web_name",
        "team_short_name",
        "position",
        "squad_slot",
        "selected_by_percent",
        "form",
        "ep_next",
        "status",
        "fixtures",
    )
    return {
        **{name: player[name] for name in copied},
        "next3_avg_fdr": next3,
        "next5_avg_fdr": next5,
        "flags": [],
    }


DIFFERENTIALS_FACTS = {
    "strategy_id": "differentials",
    **HEADER,
    "threshold": "5.0",
    "tough_run_threshold": "3.67",
    "count": 4,
    "next_window_gameweeks": 5,
    "players": [
        differential(ALYSSON, "2.33", "2.80"),
        differential(RUDONI, "2.67", "3.20"),
        differential(BRANTHWAITE, "3.00", "2.60"),
        differential(ROBERTSON, "2.67", "3.00"),
    ],
}
DIFFERENTIALS_VERDICT = {
    "strategy_id": "differentials",
    "outcome": "on_track",
    "summary": "Differentials you own (owned by at most 5.0% of all managers): 4. "
    "Alysson (0.9%, form 7.0, next-5 average FDR 2.80); "
    "Rudoni (2.1%, form 5.8, next-5 average FDR 3.20); "
    "Branthwaite (2.2%, form 4.5, next-5 average FDR 2.60); "
    "Robertson (2.8%, form 5.5, next-5 average FDR 3.00).",
    "fact_refs": refs(
        "/threshold",
        "/count",
        "/next_window_gameweeks",
        rows={"players": (4, ["web_name", "selected_by_percent", "form", "next5_avg_fdr"])},
    ),
}


def test_differentials_worked_example() -> None:
    facts, verdict = judge("differentials")
    assert dump(facts) == DIFFERENTIALS_FACTS
    assert dump(verdict) == DIFFERENTIALS_VERDICT
    assert [(p.web_name, p.form, p.squad_slot) for p in facts.players] == [
        ("Alysson", "7.0", 7),
        ("Rudoni", "5.8", 10),
        ("Branthwaite", "4.5", 4),
        ("Robertson", "5.5", 3),
    ]


@pytest.mark.parametrize(("threshold", "count"), [("2.8", 4), ("2.7", 3), ("12.1", 5), ("0.8", 0)])
def test_differential_threshold_is_inclusive(threshold: str, count: int) -> None:
    ctx = context(thresholds=thresholds(differential_ownership_pct=threshold))
    assert judge("differentials", ctx)[0].count == count


def test_differential_threshold_changes() -> None:
    narrower = thresholds(differential_ownership_pct="2.5")
    _, verdict = judge("differentials", context(thresholds=narrower))
    assert verdict.outcome == VerdictOutcome.on_track
    assert verdict.summary == (
        "Differentials you own (owned by at most 2.5% of all managers): 3. "
        "Alysson (0.9%, form 7.0, next-5 average FDR 2.80); "
        "Rudoni (2.1%, form 5.8, next-5 average FDR 3.20); "
        "Branthwaite (2.2%, form 4.5, next-5 average FDR 2.60)."
    )

    tougher = thresholds(tough_run_fdr="2.67")
    facts, verdict = judge("differentials", context(thresholds=tougher))
    assert facts.tough_run_threshold == "2.67"
    assert verdict.outcome == VerdictOutcome.consider_action
    assert verdict.summary == (
        f"{DIFFERENTIALS_VERDICT['summary']} "
        "Flagged: Rudoni (tough run); Branthwaite (tough run); Robertson (tough run)."
    )
    assert verdict.fact_refs == [
        *DIFFERENTIALS_VERDICT["fact_refs"],
        "/players/1/flags",
        "/players/2/flags",
        "/players/3/flags",
    ]


def test_owning_no_differentials_is_on_track() -> None:
    ctx = context(thresholds=thresholds(differential_ownership_pct="0.5"))
    facts, verdict = judge("differentials", ctx)
    assert facts.players == []
    assert verdict.outcome == VerdictOutcome.on_track
    assert verdict.summary == "Differentials you own (owned by at most 0.5% of all managers): 0."


@pytest.mark.parametrize(
    ("change", "flags", "labels"),
    [
        ({"next3_avg_fdr": "3.67"}, ["tough_run"], "tough run"),
        ({"next3_avg_fdr": "3.33"}, [], None),
        ({"next3_avg_fdr": None}, [], None),
        ({"status": "d"}, [], None),
        *(
            ({"status": status}, ["not_expected_to_play"], "not expected to play")
            for status in "isun"
        ),
        (
            {"status": "i", "next3_avg_fdr": "4.00"},
            ["not_expected_to_play", "tough_run"],
            "not expected to play, tough run",
        ),
    ],
)
def test_differential_flags(change: dict[str, Any], flags: list[str], labels: str | None) -> None:
    """Constructed: Alysson's availability or run is changed."""
    facts, verdict = judge("differentials", context(squad=squad({ALYSSON: change})))
    assert dump(facts)["players"][0]["flags"] == flags
    expected = "consider_action" if flags else "on_track"
    assert verdict.outcome == expected
    flagged = f" Flagged: Alysson ({labels})." if flags else ""
    assert verdict.summary == DIFFERENTIALS_VERDICT["summary"] + flagged


def test_a_differential_without_fixtures_or_expected_points() -> None:
    change = {"next3_avg_fdr": None, "next5_avg_fdr": None, "fixtures": [], "ep_next": None}
    facts, verdict = judge("differentials", context(squad=squad({ALYSSON: change})))
    assert (facts.players[0].next5_avg_fdr, facts.players[0].ep_next) == (None, None)
    assert "Alysson (0.9%, form 7.0, next-5 average FDR no fixtures);" in verdict.summary


# --- Fixture swings ---

EVE_SWING = {
    "team_id": 9,
    "team_short_name": "EVE",
    "prev5_avg_fdr": "3.60",
    "next5_avg_fdr": "2.60",
    "delta": "-1.00",
    "direction": "easier",
}
RIGHT_SIDE = [
    {
        "element_id": element_id,
        "web_name": name,
        "team_short_name": "EVE",
        "squad_slot": slot,
        "delta": "-1.00",
    }
    for element_id, name, slot in ((BRANTHWAITE, "Branthwaite", 4), (TARKOWSKI, "Tarkowski", 13))
]
SWINGS_FACTS = {
    "strategy_id": "fixture_swings",
    **HEADER,
    "threshold": "1.0",
    "teams_evaluated": 20,
    "next_window_gameweeks": 5,
    "prev_window_gameweeks": 5,
    "swings_count": 1,
    "swings": [EVE_SWING],
    "right_side": RIGHT_SIDE,
    "wrong_side": [],
}
SWING_FIELDS = ["team_short_name", "prev5_avg_fdr", "next5_avg_fdr", "delta"]
SWING_WINDOWS = ("/threshold", "/swings_count", "/prev_window_gameweeks", "/next_window_gameweeks")
SWINGS_VERDICT = {
    "strategy_id": "fixture_swings",
    "outcome": "on_track",
    "summary": "Teams swinging by at least 1.0 FDR: 1 (EVE, previous 5 average 3.60, next 5 "
    "average 2.60, change -1.00). Your players on the right side: Branthwaite, Tarkowski. "
    "On the wrong side: none.",
    "fact_refs": refs(
        *SWING_WINDOWS, rows={"swings": (1, SWING_FIELDS), "right_side": (2, ["web_name"])}
    ),
}

# team, sum of the previous five, sum of the next five, change; all 20 teams
SWING_TABLE = """
EVE 18 13 -1.00
COV 12 16 0.80
BHA 17 14 -0.60
CRY 14 17 0.60
HUL 16 19 0.60
NFO 18 15 -0.60
BOU 14 16 0.40
CHE 14 16 0.40
LIV 16 14 -0.40
MUN 17 15 -0.40
ARS 16 15 -0.20
AVL 13 14 0.20
BRE 15 16 0.20
IPS 14 15 0.20
NEW 16 15 -0.20
TOT 14 15 0.20
"""


def test_fixture_swings_worked_example() -> None:
    facts, verdict = judge("fixture_swings")
    assert dump(facts) == SWINGS_FACTS
    assert dump(verdict) == SWINGS_VERDICT


def test_every_team_swing_of_the_worked_example() -> None:
    """At 0.2 every team with a change qualifies; the four others have none."""
    facts, _ = judge("fixture_swings", context(thresholds=thresholds(fixture_swing_fdr="0.2")))
    rows = [line.split() for line in SWING_TABLE.split("\n")[1:-1]]
    assert [
        (s.team_short_name, s.prev5_avg_fdr, s.next5_avg_fdr, s.delta, s.direction)
        for s in facts.swings
    ] == [
        (
            team,
            f"{Decimal(previous) / 5:.2f}",
            f"{Decimal(ahead) / 5:.2f}",
            delta,
            "easier" if delta.startswith("-") else "harder",
        )
        for team, previous, ahead, delta in rows
    ]
    slots = [player.squad_slot for player in facts.right_side]
    assert slots == sorted(slots)
    assert [player.web_name for player in facts.wrong_side] == [
        "Robertson",
        "Rogers",
        "Alysson",
        "Tavernier",
        "Rudoni",
        "João Pedro",
    ]


def test_a_swing_threshold_change_flips_the_verdict() -> None:
    facts, verdict = judge(
        "fixture_swings", context(thresholds=thresholds(fixture_swing_fdr="0.8"))
    )
    assert verdict.outcome == VerdictOutcome.consider_action
    assert verdict.summary == (
        "Teams swinging by at least 0.8 FDR: 2 (EVE, previous 5 average 3.60, next 5 average 2.60, "
        "change -1.00; COV, previous 5 average 2.40, next 5 average 3.20, change 0.80). "
        "Your players on the right side: Branthwaite, Tarkowski. On the wrong side: Rudoni."
    )
    assert dump(facts)["wrong_side"] == [
        {
            "element_id": RUDONI,
            "web_name": "Rudoni",
            "team_short_name": "COV",
            "squad_slot": 10,
            "delta": "0.80",
        }
    ]
    assert verdict.fact_refs == refs(
        *SWING_WINDOWS,
        rows={
            "swings": (2, SWING_FIELDS),
            "right_side": (2, ["web_name"]),
            "wrong_side": (1, ["web_name"]),
        },
    )

    _, verdict = judge("fixture_swings", context(thresholds=thresholds(fixture_swing_fdr="0.81")))
    assert verdict.outcome == VerdictOutcome.on_track
    facts, verdict = judge(
        "fixture_swings", context(thresholds=thresholds(fixture_swing_fdr="1.2"))
    )
    assert (facts.swings, facts.right_side, facts.wrong_side) == ([], [], [])
    assert verdict.outcome == VerdictOutcome.on_track
    assert verdict.summary == "Teams swinging by at least 1.2 FDR: 0."
    assert verdict.fact_refs == list(SWING_WINDOWS)


@pytest.mark.parametrize(
    ("ahead", "behind", "delta", "swings"),
    [
        ([4, 3, 3, 3, 3, 3], [3, 2, 2, 2, 2], "0.97", False),
        ([3, 3, 3, 3, 3, 3], [2, 2, 2, 2, 2], "1.00", True),
        ([3, 2, 2, 2, 2], [4, 3, 3, 3, 3, 3], "-0.97", False),
    ],
)
def test_swing_boundary_on_synthetic_fixtures(
    ahead: list[int], behind: list[int], delta: str, swings: bool
) -> None:
    """Invented rows for COV. The window with six fixtures has a double gameweek."""
    weeks = [*zip([13, 14, 15, 16, 17, 17], ahead), *zip([8, 9, 10, 11, 12, 12], behind)]  # noqa: B905
    rows = [fixture(9000 + n, week, COV, 1, fdr, 3) for n, (week, fdr) in enumerate(weeks)]
    facts, _ = judge("fixture_swings", context(fixtures=rows))
    assert [(s.team_short_name, s.delta) for s in facts.swings] == ([("COV", delta)] * swings)
    assert facts.teams_evaluated == 2  # only COV and the opponent have fixtures


def test_a_team_without_fixtures_in_a_window_is_not_evaluated() -> None:
    """Constructed: COV's next five gameweeks are postponed."""
    rows = fixtures()
    for row in rows:
        if COV in (row.team_h_id, row.team_a_id) and row.gameweek in range(13, 18):
            row.gameweek = None
    low = thresholds(fixture_swing_fdr="0.2")
    facts, _ = judge("fixture_swings", context(fixtures=rows, thresholds=low))
    assert facts.teams_evaluated == 19
    assert "COV" not in {swing.team_short_name for swing in facts.swings}


def test_fdr_values_read_the_side_and_the_window() -> None:
    rows = [
        fixture(1, 13, COV, 1, 2, 5),
        fixture(2, 14, 1, COV, 5, 3),
        fixture(3, 15, COV, 1, 4, 5),
        fixture(4, None, COV, 1, 1, 5),
        fixture(5, 14, 1, 2, 5, 5),
    ]
    assert fdr_values(rows, COV, 13, 14) == [2, 3]
    assert fdr_values(rows, COV, 15, 38) == [4]


# --- Captaincy ---

# rank, element, name, team, position, slot, ep_next, form, FDR, ownership, tier, status, chance
CAPTAIN_OPTIONS = """
1 52 Alysson AVL MID 7 7.0 7.0 3.00 0.9 differential a 100
2 68 Tavernier BOU MID 8 6.0 6.0 4.00 35.0 template a -
3 183 Rudoni COV MID 10 5.8 5.8 2.00 2.1 differential a 100
4 502 Robertson TOT DEF 3 5.5 5.5 2.00 2.8 differential a 100
5 40 Rogers CHE MID 6 4.5 4.5 2.00 54.0 template a -
6 230 Branthwaite EVE DEF 4 4.5 4.5 3.00 2.2 differential a 100
7 115 De_Cuyper BHA DEF 2 4.5 4.5 4.00 51.2 template a -
8 411 Haaland MCI FWD 11 3.8 3.8 3.00 75.4 template a 100
9 504 Vuskovic BHA DEF 5 3.6 4.8 4.00 12.1 other d 75
10 1 Raya ARS GKP 1 3.5 3.5 4.00 42.5 template a 100
11 13 Rice ARS MID 9 2.6 3.5 4.00 13.3 other d 75
"""


def captain_options() -> list[dict[str, Any]]:
    options = []
    for line in CAPTAIN_OPTIONS.split("\n")[1:-1]:
        rank, element, name, team, position, slot, ep_next, form, fdr, own, tier, status, chance = (
            line.split()
        )
        options.append(
            {
                "rank": int(rank),
                "element_id": int(element),
                "web_name": name.replace("_", " "),
                "team_short_name": team,
                "position": position,
                "squad_slot": int(slot),
                "ep_next": ep_next,
                "form": form,
                "g1_fixture_count": 1,
                "g1_avg_fdr": fdr,
                "selected_by_percent": own,
                "ownership_tier": tier,
                "status": status,
                "chance_of_playing_next_round": None if chance == "-" else int(chance),
                "is_captain": int(element) == HAALAND,
                "is_vice_captain": int(element) == TAVERNIER,
                "leagues": [],
            }
        )
    return options


CAPTAINCY_FACTS = {
    "strategy_id": "captaincy",
    **HEADER,
    "ownership_basis": "selected_by_percent",
    "options_count": 11,
    "options": captain_options(),
    "captain": {
        "element_id": HAALAND,
        "web_name": "Haaland",
        "rank": 8,
        "eligible": True,
        "ineligible_reason": None,
        "ep_next": "3.8",
        "selected_by_percent": "75.4",
    },
    "leagues": [],
}
CAPTAINCY_VERDICT = {
    "strategy_id": "captaincy",
    "outcome": "consider_action",
    "summary": "Your GW12 captain Haaland ranks 8 of 11 options (3.8 expected points, selected by "
    "75.4%). Top option: Alysson (7.0 expected points, selected by 0.9%).",
    "fact_refs": [
        "/squad_from_gameweek",
        "/options_count",
        "/captain/web_name",
        "/captain/rank",
        "/captain/ep_next",
        "/captain/selected_by_percent",
        "/captain/ineligible_reason",
        "/options/0/web_name",
        "/options/0/ep_next",
        "/options/0/selected_by_percent",
    ],
}
BLANK = {"fixtures": [], "fixture_counts": {"13": 0, "14": 1, "15": 1, "16": 1, "17": 1}}


def test_captaincy_worked_example() -> None:
    facts, verdict = judge("captaincy")
    assert dump(facts) == CAPTAINCY_FACTS
    assert dump(verdict) == CAPTAINCY_VERDICT


def ranking(changes: Mapping[int, Mapping[str, Any]]) -> list[int]:
    facts, _ = judge("captaincy", context(squad=squad(changes)))
    assert [option.rank for option in facts.options] == list(range(1, facts.options_count + 1))
    return [option.element_id for option in facts.options]


def test_captain_ranking_keys() -> None:
    """Constructed ties, each broken by the next key."""
    base = [int(option["element_id"]) for option in captain_options()]
    assert ranking({}) == base
    assert ranking({ALYSSON: {"ep_next": None}}) == [*base[1:], ALYSSON]
    assert ranking({TAVERNIER: {"ep_next": "7.0"}})[:2] == [ALYSSON, TAVERNIER]  # form
    level = {TAVERNIER: {"ep_next": "7.0", "form": "7.0"}}
    assert ranking(level)[:2] == [ALYSSON, TAVERNIER]  # FDR 3 before 4
    same = {VUSKOVIC: {"ep_next": "4.5", "form": "4.5"}}
    assert ranking(same)[6:8] == [DE_CUYPER, VUSKOVIC]  # both FDR 4: the lower id


def test_a_double_gameweek_averages_its_fixtures_exactly() -> None:
    """Constructed: Rogers and Branthwaite tie on points and form; a third of FDR parts them."""
    first = SQUAD_PLAYERS[str(ROGERS)]["fixtures"][0]
    counts = {**BLANK["fixture_counts"], "13": 3}

    def triple(*fdrs: int) -> dict[str, Any]:
        rows = [{**first, "fixture_id": 9000 + n, "fdr": fdr} for n, fdr in enumerate(fdrs)]
        return {"fixtures": rows, "fixture_counts": counts}

    changes = {ROGERS: triple(3, 3, 4), BRANTHWAITE: triple(3, 3, 3)}
    facts, _ = judge("captaincy", context(squad=squad(changes)))
    rows = {option.element_id: option for option in facts.options}
    assert (rows[ROGERS].g1_fixture_count, rows[ROGERS].g1_avg_fdr) == (3, "3.33")
    assert (rows[BRANTHWAITE].rank, rows[ROGERS].rank) == (5, 6)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        *(({"status": status}, f"status_{status}") for status in "isun"),
        (BLANK, "blank"),
        ({"squad_slot": 12, "status": "i", **BLANK}, "bench"),
        ({"status": "i", **BLANK}, "status_i"),
    ],
)
def test_a_captain_who_is_not_an_option(change: dict[str, Any], reason: str) -> None:
    facts, verdict = judge("captaincy", context(squad=squad({HAALAND: change})))
    captain = facts.captain
    assert (captain.rank, captain.eligible, captain.ineligible_reason) == (None, False, reason)
    assert HAALAND not in {option.element_id for option in facts.options}
    assert facts.options_count == 10
    assert verdict.outcome == VerdictOutcome.consider_action
    assert verdict.summary == (
        f"Your GW12 captain Haaland is not a captain option ({REASON_WORDS[reason]}). "
        "Top option: Alysson (7.0 expected points, selected by 0.9%)."
    )


def test_reasons_are_worded_as_on_the_web() -> None:
    source = Path(__file__).parents[2] / "frontend/src/components/strategies/captaincy-facts.tsx"
    _, body = source.read_text("utf-8").split("function reasonOf(")
    cases = re.findall(r'case "(\w+)":\s+return ["`]([^"`]+)["`];', body)
    on_the_web = {reason: words.replace("${gameweek}", "{gameweek}") for reason, words in cases}
    assert on_the_web == INELIGIBLE_REASONS
    assert set(INELIGIBLE_REASONS) == set(IneligibleReason)
    named = {reason: words.format(gameweek=GW) for reason, words in INELIGIBLE_REASONS.items()}
    assert named == REASON_WORDS


def test_the_leaf_check_wants_the_cited_reason_and_no_code() -> None:
    facts, verdict = judge("captaincy", context(squad=squad({HAALAND: {"status": "i"}})))
    for wrong in ("suspended", "status_i"):
        summary = verdict.summary.replace("injured", wrong)
        with pytest.raises(AssertionError):
            check_pointers(facts, verdict.model_copy(update={"summary": summary}))


def test_a_doubtful_captain_stays_an_option() -> None:
    facts, _ = judge("captaincy", context(squad=squad({HAALAND: {"status": "d"}})))
    assert (facts.captain.eligible, facts.captain.rank) == (True, 8)


def test_the_top_ranked_captain_is_on_track() -> None:
    _, verdict = judge("captaincy", context(squad=squad({HAALAND: {"ep_next": "7.1"}})))
    assert verdict.outcome == VerdictOutcome.on_track
    assert verdict.summary == (
        "Your GW12 captain Haaland is the top-ranked option "
        "(7.1 expected points, selected by 75.4%)."
    )


def test_missing_expected_points_are_said_to_be_missing() -> None:
    changes = {element_id: {"ep_next": None} for element_id in map(int, SQUAD_PLAYERS)}
    facts, verdict = judge("captaincy", context(squad=squad(changes)))
    assert facts.captain.ep_next is None
    assert verdict.summary == (
        "Your GW12 captain Haaland ranks 9 of 11 options (no expected points, selected by 75.4%). "
        "Top option: Alysson (no expected points, selected by 0.9%)."
    )


def test_nobody_to_captain_is_not_applicable() -> None:
    changes = {element_id: {"status": "i"} for element_id in map(int, SQUAD_PLAYERS)}
    facts, verdict = judge("captaincy", context(squad=squad(changes)))
    assert (facts.options, facts.options_count) == ([], 0)
    assert dump(verdict) == {
        "strategy_id": "captaincy",
        "outcome": "not_applicable",
        "summary": "No player in your starting XI is available to captain.",
        "fact_refs": ["/options_count"],
    }


@pytest.mark.parametrize(
    ("change", "element_id", "tier"),
    [
        ({"template_ownership_pct": "35.0"}, TAVERNIER, "template"),
        ({"template_ownership_pct": "36.0"}, TAVERNIER, "other"),
        ({"differential_ownership_pct": "2.8"}, ROBERTSON, "differential"),
        ({"differential_ownership_pct": "2.7"}, ROBERTSON, "other"),
    ],
)
def test_ownership_tiers(change: dict[str, str], element_id: int, tier: str) -> None:
    facts, verdict = judge("captaincy", context(thresholds=thresholds(**change)))
    tiers = {option.element_id: option.ownership_tier for option in facts.options}
    assert tiers[element_id] == tier
    assert verdict.summary == CAPTAINCY_VERDICT["summary"]


def test_captain_options_in_invented_leagues() -> None:
    leagues = [
        league(9002, {HAALAND: ("92.31", "161.54")}, n_entries=12),
        league(9001, {HAALAND: ("100.00", "150.00"), ALYSSON: ("7.69", "7.69")}),
        LeagueContext(league=mini_league(9003), entries=[]),
    ]
    facts, verdict = judge("captaincy", context(leagues=leagues))
    rows = {option["element_id"]: option["leagues"] for option in dump(facts)["options"]}
    assert rows[HAALAND] == [
        {
            "league_id": 9001,
            "league_status": "complete",
            "ml_own_pct": "100.00",
            "ml_eo_pct": "150.00",
        },
        {
            "league_id": 9002,
            "league_status": "partial",
            "ml_own_pct": "92.31",
            "ml_eo_pct": "161.54",
        },
    ]
    assert [row["league_id"] for row in rows[ALYSSON]] == [9001]
    assert dump(facts)["leagues"] == [
        {"league_id": league_id, "rival_free_hits": None} for league_id in (9001, 9002)
    ]
    assert dump(verdict) == CAPTAINCY_VERDICT


# --- Chip timing ---


def chip(name: str, start: int) -> dict[str, Any]:
    return {
        "name": name,
        "window_start_gameweek": start,
        "window_stop_gameweek": 19,
        "gameweeks_left": 7,
        "expires_this_gameweek": False,
    }


CHIPS_FACTS = {
    "strategy_id": "chips",
    **HEADER,
    "chips_count": 4,
    "chips_available": [chip("3xc", 1), chip("bboost", 1), chip("freehit", 2), chip("wildcard", 2)],
    "scan_through_gameweek": 19,
    "special_gameweeks": [],
    "unscheduled_fixture_count": 0,
}
CHIPS_VERDICT = {
    "strategy_id": "chips",
    "outcome": "on_track",
    "summary": "You have 4 chips available: Triple captain, Bench boost, Free hit, Wildcard. "
    "No blank or double gameweek is scheduled up to gameweek 19.",
    "fact_refs": [
        "/chips_count",
        *(f"/chips_available/{index}/name" for index in range(4)),
        "/scan_through_gameweek",
    ],
}


def played(name: ChipName, gameweek: int) -> ChipPlay:
    return ChipPlay(manager_id=1, name=name, gameweek=gameweek, played_at=FETCHED)


def test_chips_worked_example() -> None:
    facts, verdict = judge("chips")
    assert dump(facts) == CHIPS_FACTS
    assert dump(verdict) == CHIPS_VERDICT
    assert {c.name for c in facts.chips_available} == set(squad().chips_available)


def test_a_played_chip_is_gone() -> None:
    """The design's labelled variant: bench boost played in gameweek 10."""
    facts, verdict = judge("chips", context(chip_plays=[played(ChipName.bboost, 10)]))
    assert facts.chips_count == 3
    assert verdict.summary == (
        "You have 3 chips available: Triple captain, Free hit, Wildcard. "
        "No blank or double gameweek is scheduled up to gameweek 19."
    )


@pytest.mark.parametrize(
    ("name", "gameweek", "gone"),
    [
        (ChipName.wildcard, 2, True),
        (ChipName.wildcard, 1, False),
        (ChipName.wildcard, 19, True),
        (ChipName.wildcard, 20, False),
    ],
)
def test_a_play_uses_only_the_window_it_is_in(name: ChipName, gameweek: int, gone: bool) -> None:
    facts, _ = judge("chips", context(chip_plays=[played(name, gameweek)]))
    assert (name not in {c.name for c in facts.chips_available}) is gone


def test_no_chips_is_not_applicable() -> None:
    facts, verdict = judge("chips", context(chip_plays=[played(name, 5) for name in ChipName]))
    assert dump(facts) == {
        **CHIPS_FACTS,
        "chips_count": 0,
        "chips_available": [],
        "scan_through_gameweek": None,
    }
    assert dump(verdict) == {
        "strategy_id": "chips",
        "outcome": "not_applicable",
        "summary": "You have no chips available in gameweek 13.",
        "fact_refs": ["/chips_count", "/gameweek"],
    }


def test_one_chip_is_a_chip() -> None:
    plays = [played(name, 5) for name in ChipName if name != ChipName.triple_captain]
    facts, verdict = judge("chips", context(chip_plays=plays))
    assert facts.chips_count == 1
    assert verdict.summary == (
        "You have 1 chip available: Triple captain. "
        "No blank or double gameweek is scheduled up to gameweek 19."
    )


def test_chips_are_named_as_on_the_web() -> None:
    words = Path(__file__).parents[2] / "frontend/src/lib/words.ts"
    [record] = re.findall(
        r"export const CHIPS\b[^{]*\{(.*?)\}", words.read_text("utf-8"), re.DOTALL
    )
    on_the_web = dict(re.findall(r'"?(\w+)"?: "([^"]+)"', record))
    assert {chip.value: name for chip, name in CHIP_NAMES.items()} == on_the_web == CHIP_WORDS
    assert set(CHIP_NAMES) == set(ChipName)


def test_a_tough_run_is_judged_by_as_many_gameweeks_as_on_the_web() -> None:
    screen = (
        Path(__file__).parents[2] / "frontend/src/components/strategies/differentials-facts.tsx"
    )
    [on_the_web] = re.findall(r"^const TOUGH_WINDOW = (\d+);$", screen.read_text("utf-8"), re.M)
    haaland = squad().players["411"].fixtures
    judged = {fixture.gameweek for fixture in _next_three(haaland, GW)}
    assert len({fixture.gameweek for fixture in haaland}) > len(judged)
    assert int(on_the_web) == len(judged) == report_counts(squad()).windows.short


def test_the_leaf_check_wants_the_cited_chip_and_no_code() -> None:
    """The check itself: another chip's name, or a raw code, is not behind the cited leaves."""
    facts, verdict = judge("chips", context(chip_plays=[played(ChipName.bboost, 10)]))
    for wrong in ("Bench boost", "freehit"):
        summary = verdict.summary.replace("Free hit", wrong)
        with pytest.raises(AssertionError):
            check_pointers(facts, verdict.model_copy(update={"summary": summary}))


@pytest.mark.parametrize(("stop", "expires"), [(13, True), (14, False)])
def test_an_expiring_chip_is_worth_acting_on(stop: int, expires: bool) -> None:
    """Constructed: the bench boost window is cut short."""
    ctx = context()
    next(w for w in ctx.chip_windows if w.id == 4).stop_event = stop
    facts, verdict = judge("chips", ctx)
    first = facts.chips_available[0]  # the earliest to end now leads the list
    assert (first.name, first.gameweeks_left) == (ChipName.bboost, stop - 12)
    assert first.expires_this_gameweek is expires
    assert verdict.outcome == ("consider_action" if expires else "on_track")
    ending = " Bench boost expires after gameweek 13." if expires else ""
    assert verdict.summary == (
        "You have 4 chips available: Bench boost, Triple captain, Free hit, Wildcard. "
        f"No blank or double gameweek is scheduled up to gameweek 19.{ending}"
    )
    assert ("/chips_available/0/window_stop_gameweek" in verdict.fact_refs) is expires


def moved(gameweek: int | None) -> list[Fixture]:
    """Constructed: the GW14 fixture TOT v ARS is moved or postponed."""
    rows = fixtures()
    next(row for row in rows if row.id == 140).gameweek = gameweek
    return rows


def test_blank_and_double_gameweeks() -> None:
    facts, verdict = judge("chips", context(fixtures=moved(16)))
    teams = {"team_short_names": ["ARS", "TOT"], "squad_player_ids": [1, 502, 13]}
    assert dump(facts)["special_gameweeks"] == [
        {"gameweek": 14, "kind": "blank", **teams, "squad_player_count": 3},
        {"gameweek": 16, "kind": "double", **teams, "squad_player_count": 3},
    ]
    assert facts.unscheduled_fixture_count == 0
    assert verdict.outcome == VerdictOutcome.consider_action
    assert verdict.summary == (
        "You have 4 chips available: Triple captain, Bench boost, Free hit, Wildcard. "
        "Blank gameweek 14: ARS, TOT (3 of your players). "
        "Double gameweek 16: ARS, TOT (3 of your players)."
    )
    assert verdict.fact_refs == refs(
        *CHIPS_VERDICT["fact_refs"],
        rows={"special_gameweeks": (2, ["gameweek", "team_short_names", "squad_player_count"])},
    )


def test_a_postponed_fixture_is_a_blank_and_counted() -> None:
    facts, _ = judge("chips", context(fixtures=moved(None)))
    assert [(s.gameweek, s.kind) for s in facts.special_gameweeks] == [(14, "blank")]
    assert facts.unscheduled_fixture_count == 1


@pytest.mark.parametrize(("gameweek", "found"), [(19, True), (20, False)])
def test_the_scan_stops_with_the_last_window(gameweek: int, found: bool) -> None:
    """Constructed: BRE v MCI of GW14 is played again in `gameweek`, as an extra fixture."""
    extra = fixture(9999, gameweek, 4, 15, 3, 3)
    facts, verdict = judge("chips", context(fixtures=[*fixtures(), extra]))
    assert [(s.gameweek, s.kind) for s in facts.special_gameweeks] == [(19, "double")] * found
    assert verdict.outcome == ("consider_action" if found else "on_track")


def test_a_special_gameweek_matters_without_squad_players_in_it() -> None:
    extra = fixture(9999, 15, 4, 17, 3, 3)  # BRE and NEW: nobody in the squad
    facts, verdict = judge("chips", context(fixtures=[*fixtures(), extra]))
    assert (facts.special_gameweeks[0].squad_player_ids, verdict.outcome) == (
        [],
        VerdictOutcome.consider_action,
    )
    assert " (0 of your players)." in verdict.summary


# --- Running them all ---

NEEDS_LEAGUE_FACTS = {"strategy_id": "minileague", **HEADER, "missing": ["league"]}
NEEDS_LEAGUE_VERDICT = {
    "strategy_id": "minileague",
    "outcome": "needs_league_data",
    "summary": "Mini-league tactics needs league data: none of your private leagues has been "
    "analysed yet.",
    "fact_refs": ["/missing/0"],
}
WORKED: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("template", TEMPLATE_FACTS, TEMPLATE_VERDICT),
    ("differentials", DIFFERENTIALS_FACTS, DIFFERENTIALS_VERDICT),
    ("fixture_swings", SWINGS_FACTS, SWINGS_VERDICT),
    ("captaincy", CAPTAINCY_FACTS, CAPTAINCY_VERDICT),
    ("chips", CHIPS_FACTS, CHIPS_VERDICT),
    ("minileague", NEEDS_LEAGUE_FACTS, NEEDS_LEAGUE_VERDICT),
]


def test_registry() -> None:
    squad_only = frozenset({DataNeed.squad})
    assert [(s.id, s.title, s.needs, s.uses_league_if_available) for s in REGISTRY] == [
        ("template", "Template players", squad_only, True),
        ("differentials", "Differentials", squad_only, False),
        ("fixture_swings", "Fixture swings", squad_only, False),
        ("captaincy", "Captaincy", squad_only, True),
        ("chips", "Chip timing", squad_only, False),
        (
            "minileague",
            "Mini-league tactics",
            frozenset({DataNeed.squad, DataNeed.league}),
            True,
        ),
    ]
    assert [get_strategy(strategy_id) for strategy_id in IDS] == list(REGISTRY)
    with pytest.raises(KeyError):
        get_strategy("momentum")


def expected_hash(facts: dict[str, Any], verdict: dict[str, Any]) -> str:
    """The hash as the design words it, without the code under test."""
    text = json.dumps(
        {"facts": facts, "verdict": verdict},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(text.encode()).hexdigest()


def test_run_all_reproduces_every_worked_example_and_its_hash() -> None:
    drafts = run_all(context())
    assert [(d.strategy_id, dump(d.facts), dump(d.verdict)) for d in drafts] == WORKED
    for draft, (_, facts, verdict) in zip(drafts, WORKED, strict=True):
        check_pointers(draft.facts, draft.verdict)
        assert draft.facts_hash == expected_hash(facts, verdict)
        assert draft.league_id is None


def hashes(ctx: StrategyContext) -> dict[str, str]:
    return {draft.strategy_id: draft.facts_hash for draft in run_all(ctx)}


def test_the_hash_follows_the_facts() -> None:
    before = hashes(context())
    assert hashes(context()) == before
    news = {RAYA: {"news": "Constructed news", "now_cost": 99}}
    assert hashes(context(squad=squad(news))) == before  # no strategy reads either
    after = hashes(context(squad=squad({ALYSSON: {"form": "6.9"}})))
    assert {name for name in before if before[name] != after[name]} == {
        "differentials",
        "captaincy",
    }


@pytest.mark.parametrize(
    "model", [TemplateFacts, DifferentialsFacts, FixtureSwingsFacts, CaptaincyFacts, ChipsFacts]
)
def test_stored_facts_give_the_same_verdict(model: type[StrategyFacts]) -> None:
    strategy_id, facts, verdict = WORKED[
        [TemplateFacts, DifferentialsFacts, FixtureSwingsFacts, CaptaincyFacts, ChipsFacts].index(
            model
        )
    ]
    stored = model.model_validate(facts)
    assert dump(get_strategy(strategy_id).verdict(stored)) == verdict
    with pytest.raises(ValidationError):
        model.model_validate({**facts, "extra": 1})


def test_the_report_and_the_swing_agree_on_everton() -> None:
    facts, _ = judge("fixture_swings")
    assert facts.swings[0].next5_avg_fdr == squad().players[str(BRANTHWAITE)].next5_avg_fdr


class Failing:
    """Stands in for a strategy whose detection raises."""

    id = "failing"
    title = "Failing"
    needs = frozenset({DataNeed.squad})
    uses_league_if_available = False

    def detect(self, ctx: StrategyContext) -> StrategyFacts:
        raise RuntimeError("constructed failure")

    def verdict(self, facts: StrategyFacts) -> Verdict:
        raise AssertionError("no facts, no verdict")


def test_one_failure_leaves_the_others(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(strategies, "REGISTRY", (REGISTRY[0], Failing(), *REGISTRY[1:]))
    assert [draft.strategy_id for draft in run_all(context())] == IDS
    assert "failing" in caplog.text
    assert "constructed failure" in caplog.text


class OtherFacts(StrategyFacts):
    """Not the facts of any strategy."""


@pytest.mark.parametrize("strategy", REGISTRY, ids=lambda strategy: strategy.id)
def test_every_verdict_accepts_missing_data_and_refuses_other_facts(strategy: Any) -> None:
    missing = NeedsDataFacts(strategy_id=strategy.id, **HEADER, missing=[DataNeed.league])
    assert strategy.verdict(missing).outcome == VerdictOutcome.needs_league_data
    with pytest.raises(TypeError):
        strategy.verdict(OtherFacts(strategy_id=strategy.id, **HEADER))


# --- Settings ---

DEFAULTS = {
    "template_ownership_pct": "25.0",
    "differential_ownership_pct": "5.0",
    "tough_run_fdr": "3.67",
    "fixture_swing_fdr": "1.0",
    "minileague_chase_pts_per_gw": "2.0",
}


def test_thresholds_come_from_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Thresholds.from_settings(Settings()) == Thresholds(
        **{name: Decimal(value) for name, value in DEFAULTS.items()}
    )
    monkeypatch.setenv("DELTAXI_TEMPLATE_OWNERSHIP_PCT", "60")
    ctx = context(thresholds=Thresholds.from_settings(Settings()))
    facts, verdict = judge("template", ctx)
    assert facts.threshold == "60.0"
    assert verdict.outcome == VerdictOutcome.on_track


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TEMPLATE_OWNERSHIP_PCT", "101"),
        ("DIFFERENTIAL_OWNERSHIP_PCT", "-1"),
        ("FIXTURE_SWING_FDR", "0"),
        ("MINILEAGUE_CHASE_PTS_PER_GW", "0"),
    ],
)
def test_impossible_thresholds_are_refused(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(f"DELTAXI_{name}", value)
    with pytest.raises(ValidationError):
        Settings()
