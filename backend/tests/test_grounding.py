"""T023: the grounding validator, rule by rule.

The payloads are the worked examples of the design docs (real FPL data of 2026-11-29 in a
constructed squad). `synthetic_payload.json` adds INVENTED `bank` and `chips_available` values,
only to test money and chip handling.
"""

import ast
import copy
import json
import random
import re
import unicodedata
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from test_strategies import ALYSSON, RUDONI, context, dump, judge, squad
from test_strategies import default_settings as default_settings  # an autouse fixture

from app.models import NarrativeStatus, PlayerStatus, StrategyResult
from app.narrative import grounding
from app.narrative.grounding import (
    Catalogue,
    CataloguePlayer,
    CatalogueTeam,
    GroundingViolation,
    validate,
)
from app.narrative.prompts import SYSTEM_PROMPT
from app.narrative.strategy_explainer import strategy_payload
from app.strategies._common import NOT_EXPECTED_TO_PLAY

FIXTURES = Path(__file__).parent / "fixtures"

HAALAND = "/squad/players/411"
RAYA = "/squad/players/1"
PEDRO = "/squad/players/165"
TARKOWSKI = "/squad/players/229"
TARKOWSKI_FORM = f"{TARKOWSKI}/form"
TAVERNIER = "/squad/players/68"
TEMPLATE = "/strategies/template"
FORM = f"{HAALAND}/form"
CAPTAIN = f"{HAALAND}/is_captain"
VENUE = f"{HAALAND}/fixtures/0/venue"
OPPONENT = f"{HAALAND}/fixtures/0/opponent_short_name"

type Json = dict[str, Any]
type Found = list[tuple[str, str | None]]


def load(name: str) -> Json:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


PAYLOAD = load("narrative/worked_payload.json")
SYNTHETIC = load("narrative/synthetic_payload.json")
STRATEGY_PAYLOAD = load("narrative/worked_strategy_payload.json")
_RECORDED = load("narrative/worked_catalogue.json")
CATALOGUE = Catalogue(
    players=tuple(CataloguePlayer(**player) for player in _RECORDED["players"]),
    teams=tuple(CatalogueTeam(**team) for team in _RECORDED["teams"]),
)


def specific(text: str, *refs: str) -> Json:
    return {"text": text, "kind": "specific", "fact_refs": list(refs)}


def general(text: str, *refs: str) -> Json:
    return {"text": text, "kind": "general", "fact_refs": list(refs)}


def good_report() -> Json:
    """narrative.md section 5.6."""
    return {
        "gameweek": 13,
        "sentences": [
            specific(
                "Haaland is the captain, with form 3.8 and FPL's expected points for the next "
                "gameweek also at 3.8.",
                CAPTAIN,
                FORM,
                f"{HAALAND}/ep_next",
            ),
            specific(
                "2 players are doubtful, Vuskovic and Rice, each with a 75% chance of playing.",
                "/counts/flags_by_kind/doubtful",
                "/squad/flags/0",
                "/squad/flags/3",
            ),
            specific(
                "João Pedro is injured with no return date, and Tarkowski is suspended until "
                "13 Dec, though both sit on the bench.",
                "/squad/flags/7",
                "/squad/flags/5",
                f"{PEDRO}/squad_slot",
                f"{TARKOWSKI}/squad_slot",
            ),
            specific(
                "5 players face a tough run over the next 3 fixtures, including Haaland, whose "
                "average difficulty is 3.67.",
                "/counts/flags_by_kind/tough_run",
                "/counts/windows/short",
                f"{HAALAND}/next3_avg_fdr",
            ),
            specific(
                "In GW13 Haaland has a home fixture against LEE with difficulty 3.",
                f"{HAALAND}/fixtures/0/gameweek",
                VENUE,
                OPPONENT,
                f"{HAALAND}/fixtures/0/fdr",
            ),
            general(
                "Captaincy choices are usually weighed against the strength of the opposition, "
                "because a harder fixture lowers the likely return."
            ),
        ],
    }


def good_strategy() -> Json:
    """narrative.md section 7."""
    facts = f"{TEMPLATE}/facts"
    return {
        "strategy_id": "template",
        "explanation": [
            general("Template players are the footballers owned by a large share of FPL managers."),
            general(
                "Skipping such a player is a bet against the field, because their returns reach "
                "most rival squads."
            ),
        ],
        "application": [
            specific(
                "You own 7 of the 15 template players and lack 8.",
                f"{TEMPLATE}/verdict/summary",
                f"{TEMPLATE}/verdict/outcome",
            ),
            specific(
                "You lack Groß (49.9%), the most widely owned template player you do not have.",
                f"{facts}/lacking/0/web_name",
                f"{facts}/lacking/0/selected_by_percent",
            ),
            specific(
                "Haaland, Rogers and De Cuyper are the template players you already own.",
                f"{facts}/owned/0/web_name",
                f"{facts}/owned/1/web_name",
                f"{facts}/owned/2/web_name",
            ),
        ],
    }


def token(violation: GroundingViolation) -> str | None:
    quoted = re.search(r"token='(.*?)'(?= |$)", violation.detail)
    return quoted[1] if quoted else None


def check_report(output: object, payload: Json = PAYLOAD) -> list[GroundingViolation]:
    return validate(output, payload, CATALOGUE, "report")


def check_strategy(output: object, payload: Json = STRATEGY_PAYLOAD) -> list[GroundingViolation]:
    return validate(output, payload, CATALOGUE, "strategy", "template")


def check(sentence: Json, payload: Json = PAYLOAD) -> Found:
    """The (rule, token) pairs when `sentence` replaces sentence 4 of the good report."""
    output = good_report()
    output["sentences"][4] = sentence
    violations = check_report(output, payload)
    assert {v.sentence_index for v in violations} <= {4}
    return [(v.rule, token(v)) for v in violations]


def rules(sentence: Json, payload: Json = PAYLOAD) -> list[str]:
    return [rule for rule, _ in check(sentence, payload)]


def captaincy_payload() -> Json:
    """The captaincy worked example of the strategies design, cut to the facts cited here."""
    facts = "/strategies/captaincy/facts"
    captain = {"element_id": 411, "web_name": "Haaland", "rank": 8, "ep_next": "3.8"}
    option = {"rank": 1, "element_id": 52, "web_name": "Alysson", "squad_slot": 7}
    refs = ("squad_from_gameweek", "options_count", *(f"captain/{key}" for key in captain))
    return {
        "gameweek": 13,
        "squad_as_of_gameweek": 12,
        "squad_from_gameweek": 12,
        "squad": {"players": {}},
        "strategies": {
            "captaincy": {
                "facts": {
                    "squad_as_of_gameweek": 12,
                    "squad_from_gameweek": 12,
                    "options_count": 11,
                    "options": [option],
                    "captain": captain,
                },
                "verdict": {
                    "strategy_id": "captaincy",
                    "outcome": "consider_action",
                    "summary": "Your GW12 captain Haaland ranks 8 of 11 options "
                    "(3.8 expected points, selected by 75.4%).",
                    "fact_refs": [f"{facts}/{ref}" for ref in refs],
                },
            }
        },
    }


def check_captaincy(sentence: Json, payload: Json | None = None) -> Found:
    output = good_strategy() | {"strategy_id": "captaincy", "application": [sentence] * 2}
    facts = payload or captaincy_payload()
    violations = validate(output, facts, CATALOGUE, "strategy", "captaincy")
    return [(v.rule, token(v)) for v in violations if v.sentence_index == 2]


def edited(payload: Json, pointer: str, value: object) -> Json:
    """A copy of `payload` with one leaf changed, to reach a rule the real data does not."""
    changed = copy.deepcopy(payload)
    *parents, last = pointer.split("/")[1:]
    node: Any = changed
    for segment in parents:
        node = node[int(segment)] if isinstance(node, list) else node[segment]
    node[int(last) if isinstance(node, list) else last] = value
    return changed


# --------------------------------------------------------------------------- fixtures


def test_worked_payload_is_the_report_example_with_its_exclusions() -> None:
    facts = load("report/squad_facts_worked_example.json")
    for player in facts["players"].values():
        del player["news_added"]
        for fixture in player["fixtures"]:
            for excluded in ("fixture_id", "kickoff_time", "opponent_team_id"):
                del fixture[excluded]
    for flag in facts["flags"]:
        flag["fact_refs"] = [f"/squad{ref}" for ref in flag["fact_refs"]]
    assert PAYLOAD["squad"] == facts
    assert (PAYLOAD["gameweek"], PAYLOAD["squad_as_of_gameweek"]) == (13, 12)
    assert PAYLOAD["squad_from_gameweek"] == 12


@pytest.mark.parametrize(("payload", "size"), [(PAYLOAD, 17_154), (STRATEGY_PAYLOAD, 10_321)])
def test_payload_has_the_size_the_design_states(payload: Json, size: int) -> None:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert len(text) == size


def test_synthetic_payload_only_adds_labelled_invented_values() -> None:
    synthetic: Json = copy.deepcopy(SYNTHETIC)
    assert synthetic.pop("synthetic").startswith("INVENTED")
    assert synthetic["squad"].pop("bank") == 12
    assert synthetic["squad"].pop("chips_available") == ["wildcard", "bboost"]
    assert synthetic == PAYLOAD


def test_catalogue_is_every_recorded_player_and_team() -> None:
    assert (len(CATALOGUE.players), len(CATALOGUE.teams)) == (675, 20)


# --------------------------------------------------------------------------- worked outputs


def test_good_report_passes() -> None:
    assert check_report(good_report()) == []


def test_good_strategy_passes() -> None:
    assert check_strategy(good_strategy()) == []


def test_unknown_player_is_rejected() -> None:
    output = good_report()
    output["sentences"][4] = specific("Wirtz is a strong alternative captain this week.", CAPTAIN)
    assert check_report(output) == [
        GroundingViolation(
            "R4", 4, "player token='wirtz' (id [366]) is not a player at this sentence's fact_refs"
        ),
        GroundingViolation("R4b", 4, "cited player 411 (Haaland) is not named in the sentence"),
        GroundingViolation(
            "R9", 4, "claim word token='captain' is not supported by any cited fact"
        ),
    ]


def test_invented_number_is_rejected() -> None:
    output = good_report()
    output["sentences"][4] = specific("Haaland's form is 4.6.", FORM)
    assert check_report(output) == [
        GroundingViolation(
            "R6", 4, "number token='4.6' matches no value at this sentence's fact_refs"
        )
    ]


def test_stale_gameweek_is_rejected() -> None:
    output = good_report()
    output["gameweek"] = 12
    output["sentences"][4]["text"] = (
        "Haaland has a home fixture against LEE in GW12 with difficulty 3."
    )
    assert check_report(output) == [
        GroundingViolation("R7", None, "ReportSummary.gameweek is 12, payload gameweek is 13"),
        GroundingViolation(
            "R7",
            4,
            "gameweek token='gw12' is neither the payload gameweek 13 nor a gameweek value at "
            "this sentence's fact_refs",
        ),
    ]


def test_strategy_with_wrong_counts_is_rejected() -> None:
    output = good_strategy()
    output["application"][0]["text"] = "You own 7 of the 16 template players and lack 9."
    assert [(v.rule, v.sentence_index, token(v)) for v in check_strategy(output)] == [
        ("R6", 2, "16"),
        ("R6", 2, "9"),
    ]


def test_strategy_for_another_id_is_rejected() -> None:
    output = good_strategy() | {"strategy_id": "captaincy"}
    assert [(v.rule, v.sentence_index) for v in check_strategy(output)] == [("R1", None)]


# --------------------------------------------------------------------------- R1


def test_r1_missing_field_returns_at_once() -> None:
    output = {"gameweek": 13, "sentences": [{"text": "Haaland is captain.", "kind": "specific"}]}
    assert [(v.rule, v.sentence_index) for v in check_report(output)] == [("R1", 0)]


@pytest.mark.parametrize(
    "output",
    [
        None,
        "not an object",
        {"gameweek": 13},
        good_report() | {"extra": 1},
        good_report() | {"gameweek": "13"},
        good_report() | {"gameweek": True},
    ],
)
def test_r1_whole_output_schema(output: object) -> None:
    violations = check_report(output)
    assert violations
    assert {(v.rule, v.sentence_index) for v in violations} == {("R1", None)}


def test_r1_unknown_kind_and_extra_field_point_at_the_sentence() -> None:
    output = good_strategy()
    output["application"][1]["kind"] = "opinion"
    output["application"][2]["note"] = "x"
    assert [(v.rule, v.sentence_index) for v in check_strategy(output)] == [("R1", 3), ("R1", 4)]


@pytest.mark.parametrize(("count", "expected"), [(2, ["R1"]), (3, []), (10, []), (11, ["R1"])])
def test_r1_report_length(count: int, expected: list[str]) -> None:
    output = good_report()
    output["sentences"] = (output["sentences"] * 2)[:count]
    violations = check_report(output)
    assert [v.rule for v in violations] == expected
    assert all(v.sentence_index is None for v in violations)


@pytest.mark.parametrize(
    ("section", "count", "expected"),
    [
        ("explanation", 1, ["R1"]),
        ("explanation", 4, []),
        ("explanation", 5, ["R1"]),
        ("application", 1, ["R1"]),
        ("application", 2, []),
        ("application", 6, []),
        ("application", 7, ["R1"]),
    ],
)
def test_r1_strategy_length(section: str, count: int, expected: list[str]) -> None:
    output = good_strategy()
    output[section] = (output[section] * 4)[:count]
    assert [v.rule for v in check_strategy(output)] == expected


@pytest.mark.parametrize("outcome", ["not_applicable", "needs_league_data"])
def test_r1_one_application_sentence_when_the_verdict_does_not_apply(outcome: str) -> None:
    payload = edited(STRATEGY_PAYLOAD, f"{TEMPLATE}/verdict/outcome", outcome)
    output = good_strategy()
    output["application"] = output["application"][:1]
    assert check_strategy(output, payload) == []
    output["application"] = []
    assert [v.rule for v in check_strategy(output, payload)] == ["R1"]


@pytest.mark.parametrize(
    "text",
    [
        "Haaland is captain. He has form 3.8.",
        "Haaland is captain! He has form 3.8.",
        "Haaland is captain\nwith form 3.8.",
        "Haaland is <b>captain</b> with form 3.8.",
        "Haaland is captain, see https://example.com for more.",
        "Haaland is captain, see www.example.com for more.",
        "Haaland is captain with form 3.8 " + "and so on " * 12,
        "Haaland is captain with form 3.8 " + "x" * 400,
    ],
)
def test_r1_sentence_shape(text: str) -> None:
    assert rules(specific(text, CAPTAIN, FORM)) == ["R1"]


def test_r1_forty_words_pass() -> None:
    text = "Haaland is captain with form 3.8 " + " ".join(["indeed"] * 34)
    assert len(text.split()) == 40
    assert rules(specific(text, CAPTAIN, FORM)) == []
    assert rules(specific(text + " indeed", CAPTAIN, FORM)) == ["R1"]


@pytest.mark.parametrize(
    "text",
    [
        "Wi\u200brtz and Haaland have form 3.8.",
        "Haaland has form 3.\u200d8.",
        "Haaland has form 3.8 and is in\u2060jured.",
        "Haaland has form 3.8 and is guaran\u00adteed.",
        "\ufeffHaaland has form 3.8.",
        "Haaland has\tform 3.8.",
        "Haaland has form 3.8\x00.",
        "Wi\u2065rtz and Haaland have form 3.8.",  # unassigned
        "Wi\U000e0000rtz and Haaland have form 3.8.",  # unassigned, tag block
        "Wi\ue000rtz and Haaland have form 3.8.",  # private use
        "Wi\ud800rtz and Haaland have form 3.8.",  # lone surrogate
    ],
)
def test_r1_invisible_and_control_characters(text: str) -> None:
    assert "R1" in rules(specific(text, FORM))


@pytest.mark.parametrize(
    "text",
    [
        "Wirt\u0437 and Haaland have form 3.8.",  # Cyrillic ze
        "Haaland has form 3.8, \u0391lysson too.",  # Greek capital alpha
        "Haaland has form 3.8, \u4e2d.",
        "Wi\u0280tz and Haaland have form 3.8.",  # Latin small capital R
        "Haaland has form 3.8, like H\u0251\u0251land.",  # Latin alpha
        "\uff28aaland has form 3.8.",  # full-width H
        "Haaland has form 3.8, \u212aey too.",  # Kelvin sign
    ],
)
def test_r1_look_alike_letters(text: str) -> None:
    assert rules(specific(text, FORM)) == ["R1"]


def test_r1_every_catalogue_name_is_written_in_accepted_characters() -> None:
    names = [n for p in CATALOGUE.players for n in (p.web_name, p.first_name, p.second_name)]
    for start in range(0, len(names), 5):
        assert "R1" not in rules(specific(", ".join(names[start : start + 5]), FORM))


def test_every_catalogue_string_normalises_to_ascii_letters() -> None:
    names = (CATALOGUE.player_names, CATALOGUE.team_names, CATALOGUE.team_short_names)
    strings = [name for group in names for name, _ in group]
    assert len(strings) > 675
    assert [s for s in strings if not all(c.isascii() for c in s if c.isalpha())] == []


def test_marks_without_a_combining_class_do_not_hide_a_name() -> None:
    assert check(specific("Wi\u034frt\ufe0fz and Haaland have form 3.8.", FORM)) == [
        ("R4", "wirtz")
    ]


def test_r1_a_name_ending_in_a_full_stop_is_not_a_sentence_end() -> None:
    text = "Haaland has form 3.8, unlike Bruno G. and Matheus N. this week."
    assert check(specific(text, FORM)) == [("R4", "bruno g."), ("R4", "matheus n.")]
    assert "R1" in rules(specific("Unlike Bruno G. he starts. Haaland has form 3.8.", FORM))


def test_r1_empty_text() -> None:
    assert "R1" in rules(specific("", FORM))


def test_r1_at_most_six_refs() -> None:
    refs = [
        f"{HAALAND}/{field}"
        for field in ("form", "ep_next", "status", "web_name", "now_cost", "team_id", "position")
    ]
    text = "Haaland has form 3.8, as do FPL's expected points."
    assert rules(specific(text, *refs[:6])) == []
    assert rules(specific(text, *refs)) == ["R1"]


# --------------------------------------------------------------------------- R2


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "squad/players/411/form",
        "/squad/players/411/~2form",
        "/squad/players/411/form~",
        "/squad/players/411/missing",
        "/squad/players/411/fixtures/00/fdr",
        "/squad/players/411/fixtures/-1/fdr",
        "/squad/players/411/fixtures/5/fdr",
        "/squad/players/411/fixtures/-",
        "/squad/players/411/form/0",
        "/squad/players/411",
        "/squad/players/411/fixtures",
        "/counts",
        "/squad/players/411/is_vice_captain",
    ],
)
def test_r2_invalid_reference(ref: str) -> None:
    assert rules(specific("Haaland has form 3.8.", FORM, ref)) == ["R2"]


def test_r2_the_whole_flag_list_is_not_a_reference() -> None:
    assert "R2" in rules(specific("Haaland has form 3.8.", FORM, "/squad/flags"))


def test_r2_null_leaf() -> None:
    text = "De Cuyper has form 4.5."
    player = "/squad/players/115"
    assert rules(specific(text, f"{player}/form")) == []
    refs = (f"{player}/form", f"{player}/chance_of_playing_next_round")
    assert rules(specific(text, *refs)) == ["R2"]


def test_r2_unresolved_reference_supports_nothing() -> None:
    sentence = specific("Haaland is captain.", "/squad/players/999/is_captain")
    assert rules(sentence) == ["R2", "R4", "R9"]


def test_r2_whole_flag_and_whole_fixture_are_allowed() -> None:
    assert rules(specific("Haaland is at home to LEE.", f"{HAALAND}/fixtures/0")) == []
    assert rules(specific("Tarkowski is suspended.", "/squad/flags/5")) == []


def test_r2_container_named_by_the_verdict_is_allowed() -> None:
    ref = f"{TEMPLATE}/facts/lacking"
    output = good_strategy()
    output["application"][1]["fact_refs"] = [ref]
    assert "R2" in [v.rule for v in check_strategy(output)]
    refs = [*STRATEGY_PAYLOAD["strategies"]["template"]["verdict"]["fact_refs"], ref]
    payload = edited(STRATEGY_PAYLOAD, f"{TEMPLATE}/verdict/fact_refs", refs)
    assert "R2" not in [v.rule for v in check_strategy(output, payload)]


def test_r2_escaped_segments_resolve() -> None:
    payload = copy.deepcopy(PAYLOAD)
    payload["counts"]["a/b~c"] = 41
    assert rules(specific("There are 41 of them.", "/counts/a~1b~0c"), payload) == []


def test_r2_duplicate_reference() -> None:
    assert rules(specific("Haaland has form 3.8.", FORM, FORM)) == ["R2"]


def test_r2_two_fixtures_of_one_player() -> None:
    second = f"{HAALAND}/fixtures/1/opponent_short_name"
    assert rules(specific("Haaland faces LEE then BRE.", OPPONENT, second)) == ["R2"]
    other = f"{RAYA}/fixtures/1/opponent_short_name"
    assert rules(specific("Haaland faces LEE and Raya faces TOT.", OPPONENT, other)) == []


# --------------------------------------------------------------------------- R3


def test_r3_specific_needs_a_reference() -> None:
    assert rules(specific("Haaland is in the squad.")) == ["R3", "R4"]


def test_r3_specific_needs_something_checkable() -> None:
    counts = "/counts/flags_total"
    assert rules(specific("The squad has several flags.", counts)) == ["R3"]
    assert rules(specific("The squad has 9 flags.", counts)) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Haaland is a popular captain pick.", "haaland"),
        ("Managers often target LEE defenders.", "lee"),
        ("Most managers hold 3 premium players.", "3"),
        ("Most managers hold three premium players.", "three"),
        ("Most managers wait until GW14 to act.", "gw14"),
        ("Check that your captain has a good fixture.", "your"),
        ("Check the fixtures when you're unsure.", "you"),
    ],
)
def test_r3_general_names_nothing(text: str, expected: str) -> None:
    assert check(general(text)) == [("R3", expected)]


def test_r3_general_has_no_references() -> None:
    assert rules(general("A captain with a good fixture is popular.")) == []
    assert rules(general("A captain with a good fixture is popular.", FORM)) == ["R3"]


def test_r3_strategy_sections_have_one_kind_each() -> None:
    output = good_strategy()
    output["explanation"][1], output["application"][1] = (
        output["application"][1],
        output["explanation"][1],
    )
    assert [(v.rule, v.sentence_index) for v in check_strategy(output)] == [("R3", 1), ("R3", 3)]


# --------------------------------------------------------------------------- R4 and R4b


@pytest.mark.parametrize(
    ("text", "ref"),
    [
        ("Joao Pedro has form 0.0.", f"{PEDRO}/form"),
        ("JOÃO PEDRO has form 0.0.", f"{PEDRO}/form"),
        ("Junqueira de Jesus has form 0.0.", f"{PEDRO}/form"),
        ("Erling Haaland has form 3.8.", FORM),
        ("Erling has form 3.8.", FORM),
        ("Haaland\u2019s form is 3.8.", FORM),
        ("Haaland\u02bcs form is 3.8.", FORM),
        ("Calvert-Lewin has form 5.0.", "/squad/players/346/form"),
        ("Calvert\u2011Lewin has form 5.0.", "/squad/players/346/form"),
    ],
)
def test_r4_name_forms(text: str, ref: str) -> None:
    assert check(specific(text, ref)) == []


def test_r4_every_player_in_the_catalogue_is_known() -> None:
    sentence = specific("Haaland has form 3.8, unlike Wirtz and Palmer.", FORM)
    assert check(sentence) == [("R4", "wirtz"), ("R4", "palmer")]


def test_r4_longest_name_wins() -> None:
    catalogue = Catalogue(
        players=(*CATALOGUE.players, CataloguePlayer(9001, "Lewin", "Test", "Lewin", 1)),
        teams=CATALOGUE.teams,
    )
    output = good_report()
    output["sentences"][4] = specific("Calvert-Lewin has form 5.0.", "/squad/players/346/form")
    assert validate(output, PAYLOAD, catalogue, "report") == []
    output["sentences"][4]["text"] = "Lewin and Calvert-Lewin have form 5.0."
    assert [(v.rule, token(v)) for v in validate(output, PAYLOAD, catalogue, "report")] == [
        ("R4", "lewin")
    ]


def test_r4_shared_name_passes_when_one_bearer_is_cited() -> None:
    namesake = CataloguePlayer(9001, "Haaland", "Test", "Haaland", 1)
    catalogue = Catalogue(players=(*CATALOGUE.players, namesake), teams=CATALOGUE.teams)
    output = good_report()
    output["sentences"][4] = specific("Haaland has form 3.8.", FORM)
    assert validate(output, PAYLOAD, catalogue, "report") == []


def test_r4_letters_that_do_not_decompose() -> None:
    for name in ("Odegaard", "Ødegaard", "ODEGAARD"):
        assert check(specific(f"{name} and Haaland have form 3.8.", FORM)) == [("R4", "odegaard")]
    assert check(specific("Kadioglu and Haaland have form 3.8.", FORM)) == [("R4", "kadioglu")]
    assert check(specific("Dorde and Haaland have form 3.8.", FORM)) == [("R4", "dorde")]


def test_r5_a_namesake_does_not_lend_his_team() -> None:
    namesake = CataloguePlayer(9001, "Haaland", "Test", "Haaland", 1)
    catalogue = Catalogue(players=(*CATALOGUE.players, namesake), teams=CATALOGUE.teams)
    output = good_report()
    for team, expected in (("MCI", []), ("ARS", [("R5", "ars")])):
        output["sentences"][4] = specific(f"Haaland of {team} has form 3.8.", FORM)
        found = validate(output, PAYLOAD, catalogue, "report")
        assert [(v.rule, token(v)) for v in found] == expected


def test_nested_facts_belong_to_the_player_row_they_sit_in() -> None:
    alysson = PAYLOAD["squad"]["players"]["52"]
    row = {key: alysson[key] for key in ("element_id", "web_name", "fixtures")}
    payload = copy.deepcopy(STRATEGY_PAYLOAD)
    payload["strategies"]["template"]["facts"]["players"] = [row]
    fixture = f"{TEMPLATE}/facts/players/0/fixtures/0"
    refs = (f"{fixture}/opponent_short_name", f"{fixture}/venue")
    output = good_strategy()
    output["application"][1] = specific("Alysson is at home to EVE.", *refs)
    assert check_strategy(output, payload) == []
    output["application"][1] = specific("Haaland is at home to EVE.", *refs)
    assert [v.rule for v in check_strategy(output, payload)] == ["R4", "R4b", "R5", "R9"]


def test_r4_names_match_whole_words_only() -> None:
    assert rules(specific("Haaland has a price of £15.7m.", f"{HAALAND}/now_cost")) == []


def test_r4b_cited_player_must_be_named() -> None:
    assert check(specific("The captain has form 3.8.", FORM)) == [
        ("R4b", None),
        ("R6", "3.8"),
        ("R9", "captain"),
    ]


def test_r4b_does_not_apply_to_players_reached_through_the_verdict() -> None:
    output = good_strategy()
    output["application"][0]["text"] = "You own 7 of the 15 template players and lack Groß (49.9%)."
    assert check_strategy(output) == []


def test_number_of_an_unnamed_player_in_the_verdict_grounds_nothing() -> None:
    output = good_strategy()
    output["application"][0]["text"] = "You lack Calafiori (49.9%)."
    assert [(v.rule, token(v)) for v in check_strategy(output)] == [("R6", "49.9%")]
    output["application"][0]["text"] = "You lack Calafiori (47.7%)."
    assert check_strategy(output) == []


# --------------------------------------------------------------------------- R5


@pytest.mark.parametrize("team", ["LEE", "Leeds", "Leeds United", "leeds united"])
def test_r5_cited_team_passes(team: str) -> None:
    assert check(specific(f"Haaland faces {team} at home.", OPPONENT, VENUE)) == []


@pytest.mark.parametrize(
    ("team", "expected"),
    [
        ("EVE", "eve"),
        ("Everton", "everton"),
        ("Villa", "villa"),
        ("Tottenham Hotspur", "tottenham hotspur"),
        ("Nott\u2019m Forest", "nott'm forest"),
        ("Palace", "palace"),
        ("NEW", "new"),
    ],
)
def test_r5_other_team_fails(team: str, expected: str) -> None:
    sentence = specific(f"Haaland faces {team} at home.", OPPONENT, VENUE)
    assert check(sentence) == [("R5", expected)]


def test_r5_short_names_are_case_sensitive() -> None:
    assert check(specific("Haaland has a new form of 3.8.", FORM)) == []


def test_r5_team_of_a_named_player_passes() -> None:
    assert check(specific("Haaland of MCI has form 3.8.", FORM)) == []
    assert check(specific("Haaland of Manchester City has form 3.8.", FORM)) == []


def test_r5_team_names_in_a_list() -> None:
    payload = copy.deepcopy(PAYLOAD)
    payload["counts"]["team_short_names"] = ["ARS"]
    ref = "/counts/team_short_names/0"
    assert check(specific("ARS have no fixture.", ref), payload) == []
    assert check(specific("CHE have no fixture.", ref), payload) == [("R5", "che")]


# --------------------------------------------------------------------------- R6


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("Haaland costs £15.7m.", "now_cost"),
        ("Haaland has form 3.80.", "form"),
        ("Haaland has 18,554 transfers in.", "transfers_in_event"),
        ("Haaland has 18554 transfers in.", "transfers_in_event"),
        ("Haaland is owned by 75.4% of managers.", "selected_by_percent"),
        ("Haaland has one fixture.", "fixture_counts/13"),
    ],
)
def test_r6_accepted_forms(text: str, field: str) -> None:
    assert check(specific(text, f"{HAALAND}/{field}")) == []


@pytest.mark.parametrize(
    ("text", "field", "expected"),
    [
        ("Haaland costs £15.8m.", "now_cost", "£15.8m"),
        ("Haaland costs £16m.", "now_cost", "£16m"),
        ("Haaland costs £15.7 million.", "now_cost", "£15.7 million"),
        ("Haaland costs £15.75m.", "now_cost", "£15.75m"),
        ("Haaland costs £15.7.", "now_cost", "£15.7"),
        ("Haaland costs 157.", "now_cost", "157"),
        ("Haaland has 18k transfers in.", "transfers_in_event", "18k"),
        ("Haaland has two fixtures.", "fixture_counts/13", "two"),
        ("Haaland has thirty fixtures.", "fixture_counts/13", "thirty"),
        ("Haaland has twice the fixtures.", "fixture_counts/13", "twice"),
        ("Haaland has half the form.", "form", "half"),
        ("Haaland has the first fixture.", "fixture_counts/13", "first"),
        ("Haaland is 1st for form.", "fixture_counts/13", "1st"),
        ("Haaland starts at 15:00.", "form", "15:00"),
        ("Haaland starts at 3pm.", "form", "3pm"),
        ("Haaland has form ٣.", "form", "٣"),
        ("Haaland has form .5.", "form", ".5"),
        ("Haaland costs £.5m.", "now_cost", ".5"),
        ("Haaland has 411 points.", "element_id", "411"),
    ],
)
def test_r6_rejected_forms(text: str, field: str, expected: str) -> None:
    assert check(specific(text, f"{HAALAND}/{field}")) == [("R6", expected)]


def test_r6_percent_and_free_text_numbers() -> None:
    assert check(specific("Rice has a 75% chance of playing.", "/squad/players/13/news")) == []
    assert check(specific("Rice has a 50% chance of playing.", "/squad/players/13/news")) == [
        ("R6", "50%")
    ]


def test_r6_numbers_ignore_the_sign() -> None:
    net = f"{PEDRO}/net_transfers_event"
    assert check(specific("João Pedro has net transfers of -53,417.", net)) == []
    assert check(specific("João Pedro lost 53417 managers net.", net)) == []
    price = f"{PEDRO}/cost_change_event"
    assert check(specific("João Pedro fell £0.1m.", price)) == []


def test_r6_another_players_number_does_not_count() -> None:
    refs = (FORM, "/squad/players/40/web_name")
    assert check(specific("Haaland and Rogers have form 3.8.", *refs)) == []
    assert check(specific("Haaland and Rogers have form 4.5.", *refs)) == [("R6", "4.5")]


def test_r6_money_against_the_synthetic_bank() -> None:
    bank = "/squad/bank"
    assert check(specific("You have £1.2m in the bank.", bank), SYNTHETIC) == []
    assert check(specific("You have £1.3m in the bank.", bank), SYNTHETIC) == [("R6", "£1.3m")]


# --------------------------------------------------------------------------- R7


@pytest.mark.parametrize("week", ["GW13", "gw 13", "Gameweek 13", "Game week 13", "GW thirteen"])
def test_r7_payload_gameweek_is_always_allowed(week: str) -> None:
    assert check(specific(f"Haaland plays at home in {week}.", VENUE)) == []


@pytest.mark.parametrize(
    ("week", "expected"),
    [("GW14", "gw14"), ("GW fourteen", "gw fourteen"), ("gameweek 14", "gameweek 14")],
)
def test_r7_other_gameweek_fails(week: str, expected: str) -> None:
    assert check(specific(f"Haaland plays at home in {week}.", VENUE)) == [("R7", expected)]


def test_r7_cited_gameweek_passes() -> None:
    squad_as_of = specific("Your squad is as of GW12.", "/squad_as_of_gameweek")
    assert check(squad_as_of) == []
    assert check(specific("Haaland plays in GW14.", f"{HAALAND}/fixtures/1/gameweek")) == []
    assert check(specific("Haaland plays in GW14.", f"{HAALAND}/fixture_counts/14")) == []


AFTER_FREE_HIT = edited(PAYLOAD, "/squad_from_gameweek", 11)
AS_OF, FROM = "/squad_as_of_gameweek", "/squad_from_gameweek"
GIVEN_BACK = "You played Free Hit in GW12 and FPL has given the earlier squad back, from GW11."


def test_r7_the_gameweek_of_the_squad_given_back() -> None:
    """Constructed: the worked payload as if Free Hit had been played in GW12."""
    squad_from = "Your squad is from GW11."
    assert check(specific(squad_from, FROM), AFTER_FREE_HIT) == []
    assert check(specific(squad_from, AS_OF), AFTER_FREE_HIT) == [("R7", "gw11")]
    assert check(specific("Haaland is captain in GW11.", CAPTAIN), AFTER_FREE_HIT) == [
        ("R7", "gw11")
    ]


def test_r9_a_free_hit_is_backed_by_the_two_gameweeks_that_differ() -> None:
    assert check(specific(GIVEN_BACK, AS_OF, FROM), AFTER_FREE_HIT) == []
    played = specific("You played Free Hit in GW12.", AS_OF)
    assert check(played, AFTER_FREE_HIT) == [("R9", "free hit")]
    same = specific("You played Free Hit in GW12.", AS_OF, FROM)
    assert check(same) == [("R9", "free hit")]
    other = specific("You played Wildcard in GW12.", AS_OF, FROM)
    assert check(other, AFTER_FREE_HIT) == [("R9", "wildcard")]


# Constructed: the worked payload as if Free Hit had been played in GW16. Its own gameweek stays
# GW13, which the rest of the good report names and R7 lets every sentence name.
GW16_FREE_HIT = edited(edited(PAYLOAD, AS_OF, 16), FROM, 15)
R9_FREE_HIT = ("R9", "free hit")


@pytest.mark.parametrize(
    "text",
    [
        "You played Free Hit in GW16, so this is your GW15 squad, which FPL has given back to you.",
        "You played your Free Hit in GW16, so the 15 below are your GW15 squad.",
        "Your squad is from GW15, because you played the free hit in GW16.",
        "You had played Free Hit in GW16, so this is your GW15 squad.",
        "Because you played Free Hit in GW16, FPL has given your GW15 squad back.",
        "You played Free Hit in GW16, so no transfers are needed and the GW15 squad is not gone.",
    ],
)
def test_r9_a_free_hit_is_backed_as_the_one_played_in_the_last_gameweek(text: str) -> None:
    assert check(specific(text, AS_OF, FROM), GW16_FREE_HIT) == []


@pytest.mark.parametrize(
    "text",
    [
        "Your Free Hit is still available after GW16.",
        "Use your Free Hit after GW16 to bring back your GW15 squad.",
        "You played Free Hit before GW16, in GW15.",
        "You played Free Hit in GW15, so this is your GW16 squad.",
        "You played Free Hit in GW16, so for GW13 this is your GW15 squad.",
        "Use your Free Hit in GW13.",
        "In GW16 you played Free Hit.",
    ],
)
def test_r9_anything_else_about_a_free_hit_needs_the_chip(text: str) -> None:
    assert check(specific(text, AS_OF, FROM), GW16_FREE_HIT) == [R9_FREE_HIT]


@pytest.mark.parametrize(
    "text",
    [
        "You have not played Free Hit in GW16.",
        "You never played your Free Hit in GW16.",
        "You haven't played Free Hit in GW16.",
        "You haven\u2019t played Free Hit in GW16.",
        "You cannot have played Free Hit in GW16.",
        "At no point have you played Free Hit in GW16.",
        "You neither played Free Hit in GW16 nor kept your GW15 squad.",
        "Your GW15 squad stayed, nor have you played Free Hit in GW16.",
        "Had you played Free Hit in GW16, this would be your GW15 squad.",
        "Should you have played Free Hit in GW16, this is your GW15 squad.",
        "Were you to have played Free Hit in GW16, this would be your GW15 squad.",
        "This is your GW15 squad, should you have played Free Hit in GW16.",
        "This would be your GW15 squad had they played Free Hit in GW16.",
        "This would be your GW15 squad were he to have played Free Hit in GW16.",
        "Should the manager have played Free Hit in GW16, this is the GW15 squad.",
        "Had the manager played Free Hit in GW16, this would be the GW15 squad.",
        "This would be your GW15 squad had your team played Free Hit in GW16.",
        "This would be the GW15 squad had the manager played Free Hit in GW16.",
        "Suppose you played Free Hit in GW16, then this is your GW15 squad.",
        "Supposing you played Free Hit in GW16, this is your GW15 squad.",
        "Assuming you played Free Hit in GW16, this is your GW15 squad.",
        "Imagine you played Free Hit in GW16 and this is your GW15 squad.",
        '"Were the manager to have played Free Hit in GW16, this would be the GW15 squad."',
        "If you played Free Hit in GW16, this is your GW15 squad.",
        "Unless you played Free Hit in GW16, this is not your GW15 squad.",
        "Your GW15 squad shows whether you played Free Hit in GW16.",
        "Your GW15 squad is back without having played Free Hit in GW16.",
        "So you played Free Hit in GW16?",
        '"You played Free Hit in GW16?"',
    ],
)
def test_r9_a_free_hit_that_is_denied_supposed_or_asked_about_is_not_backed(text: str) -> None:
    assert check(specific(text, AS_OF, FROM), GW16_FREE_HIT) == [R9_FREE_HIT]


def test_r9_a_second_free_hit_in_the_sentence_is_not_backed() -> None:
    text = "You played Free Hit in GW16, so use your other Free Hit after GW16."
    found = check(specific(text, AS_OF, FROM), GW16_FREE_HIT)
    assert found == [R9_FREE_HIT, R9_FREE_HIT]


def test_r9_a_free_hit_without_its_gameweek_is_not_backed() -> None:
    text = "You played Free Hit and FPL gave the earlier squad back."
    assert R9_FREE_HIT in check(specific(text, AS_OF, FROM), GW16_FREE_HIT)


RIVAL_FREE_HITS = f"{TEMPLATE}/facts/leagues/0/rival_free_hits"
FREE_HIT_CHIP, FREE_HIT_WEEK, EARLIER_SQUADS, FREE_HIT_SQUADS = (
    f"{RIVAL_FREE_HITS}/{field}"
    for field in ("chip", "gameweek", "earlier_squads", "free_hit_squads")
)
BACK = "3 of your rivals played Free Hit in GW12, and the squad FPL has given back is counted."
SOME = (  # the words of the verdict
    "Some of your rivals played Free Hit in GW12: the squad FPL has given back is counted for 3, "
    "and for 2 more it is not stored, so the Free Hit squad is counted."
)
NOT_STORED = "2 of your rivals played Free Hit in GW12, so their Free Hit squad is counted."


@pytest.mark.parametrize(
    ("text", "refs", "expected"),
    [
        (BACK, (FREE_HIT_CHIP, FREE_HIT_WEEK, EARLIER_SQUADS), []),
        (NOT_STORED, (FREE_HIT_CHIP, FREE_HIT_WEEK, FREE_HIT_SQUADS), []),
        (SOME, (FREE_HIT_CHIP, FREE_HIT_WEEK, EARLIER_SQUADS, FREE_HIT_SQUADS), []),
        (BACK, (FREE_HIT_WEEK, EARLIER_SQUADS), [("R9", "free hit")]),
        (BACK, (FREE_HIT_CHIP, FREE_HIT_WEEK, FREE_HIT_SQUADS), [("R6", "3")]),
        (BACK.replace("3", "4"), (FREE_HIT_CHIP, FREE_HIT_WEEK, EARLIER_SQUADS), [("R6", "4")]),
        (BACK.replace("12", "11"), (FREE_HIT_CHIP, EARLIER_SQUADS), [("R7", "gw11")]),
        # The sum of the two counts is no fact.
        (
            BACK.replace("3", "5"),
            (FREE_HIT_CHIP, FREE_HIT_WEEK, EARLIER_SQUADS, FREE_HIT_SQUADS),
            [("R6", "5")],
        ),
    ],
)
def test_a_rivals_free_hit_is_backed_by_its_chip_and_its_count(
    text: str, refs: tuple[str, ...], expected: Found
) -> None:
    """INVENTED: a league in which 5 rivals played Free Hit in GW12."""
    told = {"chip": "freehit", "gameweek": 12, "earlier_squads": 3, "free_hit_squads": 2}
    leagues = [{"league_id": 9001, "rival_free_hits": told}]
    payload = edited(STRATEGY_PAYLOAD, f"{TEMPLATE}/facts/leagues", leagues)
    output = good_strategy() | {"application": [specific(text, *refs)] * 2}
    violations = check_strategy(output, payload)
    assert [(v.rule, token(v)) for v in violations if v.sentence_index == 2] == expected


def test_r9_a_free_hit_needs_the_two_pointers_themselves() -> None:
    text = "You played Free Hit in GW12, so this is your GW11 squad."
    payload = edited(AFTER_FREE_HIT, "/squad/squad_as_of_gameweek", 12)
    payload = edited(payload, "/squad/squad_from_gameweek", 11)
    assert check(
        specific(text, "/squad/squad_as_of_gameweek", "/squad/squad_from_gameweek"), payload
    ) == [("R9", "free hit")]


# --------------------------------------------------------------------------- R8


@pytest.mark.parametrize(
    ("group", "text"),
    [
        ("free_transfer", "Haaland is worth a free transfer."),
        ("free_transfer", "Haaland is worth an FT."),
        ("free_transfer", "Roll your transfer and keep Haaland."),
        ("free_transfer", "Haaland is worth an extra transfer."),
        ("free_transfer", "Haaland stays with a transfer in hand."),
        ("free_transfer", "You can afford Haaland."),
        ("free_transfer", "Haaland is worth a hit."),
        ("free_transfer", "Haaland is worth carrying over."),
        ("price_prediction", "Haaland sees a price rise tomorrow."),
        ("price_prediction", "The price of Haaland will fall."),
        ("guarantee", "Haaland is guaranteed."),
        ("guarantee", "Haaland is definitely an option."),
        ("guarantee", "Haaland is a certain option."),
        ("guarantee", "Haaland is sure to feature."),
        ("own_prediction", "Haaland is predicted well."),
        ("own_prediction", "Haaland is likely to score."),
        ("own_prediction", "Haaland will score."),
        ("own_prediction", "Haaland won\u2019t blank."),
        ("date_time", "Haaland plays on Saturday."),
        ("date_time", "Haaland plays this weekend."),
        ("month", "Haaland plays in December."),
    ],
)
def test_r8_banned_groups(group: str, text: str) -> None:
    output = good_report()
    output["sentences"][4] = specific(text, f"{HAALAND}/web_name")
    details = [v.detail for v in check_report(output) if v.rule == "R8"]
    assert group in [detail.split(" ")[0] for detail in details]


@pytest.mark.parametrize(
    "text",
    [
        "You could consider Haaland given form 3.8.",
        "Haaland has form 3.8 and a high price.",
        "Haaland has form 3.8 and room is left for free choices.",
        "Haaland has form 3.8 and many transfers.",
        "Haaland has form 3.8, which ft in lower case does not change.",
        "Haaland has form 3.8 and may be worth holding.",
    ],
)
def test_r8_near_misses_pass(text: str) -> None:
    assert check(specific(text, FORM)) == []


FLAGGED = "/strategies/differentials/facts/players"
ALYSSON_FLAG, RUDONI_FLAG = f"{FLAGGED}/0/flags/0", f"{FLAGGED}/1/flags/0"
DIFFERENTIALS_SUMMARY = "/strategies/differentials/verdict/summary"
R8_PLAY = ("R8", "expected to play")
TARKOWSKI_STATUS, PEDRO_STATUS = f"{TARKOWSKI}/status", f"{PEDRO}/status"


def differentials_payload() -> Json:
    """The strategy's own facts and verdict. Constructed: Alysson is injured, Rudoni's run tough."""
    unwell = squad({ALYSSON: {"status": "i"}, RUDONI: {"next3_avg_fdr": "4.00"}})
    facts, verdict = judge("differentials", context(squad=unwell))
    result = StrategyResult(
        manager_id=1,
        gameweek=facts.gameweek,
        strategy_id="differentials",
        facts=dump(facts),
        verdict=dump(verdict),
        facts_hash="0" * 64,
        explanation_status=NarrativeStatus.not_requested,
        generated_at=unwell.source.bootstrap_fetched_at,
    )
    return strategy_payload(result, unwell)


def check_differentials(sentence: Json) -> Found:
    output = good_strategy() | {"strategy_id": "differentials", "application": [sentence] * 2}
    violations = validate(output, differentials_payload(), CATALOGUE, "strategy", "differentials")
    return [(v.rule, token(v)) for v in violations if v.sentence_index == 2]


def test_r8_the_flagged_words_of_a_verdict_may_be_repeated() -> None:
    summary = differentials_payload()["strategies"]["differentials"]["verdict"]["summary"]
    flagged = "Flagged: Alysson (not expected to play); Rudoni (tough run)."
    assert summary.endswith(f" {flagged}")
    assert check_differentials(specific(flagged, DIFFERENTIALS_SUMMARY)) == []
    assert check_differentials(specific(flagged, ALYSSON_FLAG, RUDONI_FLAG)) == []


@pytest.mark.parametrize(
    ("text", "refs"),
    [
        ("Tarkowski is not expected to play.", [TARKOWSKI_STATUS]),
        ("Tarkowski is Not Expected To Play in GW13.", [TARKOWSKI_STATUS]),
        (
            "Tarkowski and João Pedro are not expected to play.",
            [TARKOWSKI_STATUS, PEDRO_STATUS],
        ),
        ("Tarkowski (not expected to play, tough run).", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play; Haaland (tough run)", [TARKOWSKI_STATUS, FORM]),
    ],
)
def test_r8_not_expected_to_play_is_backed_by_the_players_status(
    text: str, refs: list[str]
) -> None:
    assert check(specific(text, *refs)) == []


def test_r8_accepts_the_sentence_as_the_prompt_words_it() -> None:
    several = re.search(r'"(<web_name>, <web_name> and <web_name> are not [^"]+)"', SYSTEM_PROMPT)
    one = re.search(r'"(<web_name> is not expected [^"]+)"', SYSTEM_PROMPT)
    assert one is not None and several is not None
    payload = edited(PAYLOAD, f"{HAALAND}/status", "i")
    statuses = [f"{HAALAND}/status", TARKOWSKI_STATUS, PEDRO_STATUS]
    alone = one[1].replace("<web_name>", "Tarkowski")
    assert check(specific(f"{alone}.", TARKOWSKI_STATUS), payload) == []
    more = f"{alone}; {one[1].replace('<web_name>', 'Haaland')}."
    assert check(specific(more, TARKOWSKI_STATUS, f"{HAALAND}/status"), payload) == []
    other = f"{alone}; Haaland has form 3.8."  # what the prompt rules out
    assert check(specific(other, TARKOWSKI_STATUS, FORM), payload) == [R8_PLAY]
    together = several[1]
    for name in ("Haaland", "Tarkowski", "João Pedro"):
        together = together.replace("<web_name>", name, 1)
    assert check(specific(f"{together}.", *statuses), payload) == []
    # The flag of the differentials strategy, in place of a status.
    flagged = one[1].replace("<web_name>", "Alysson")
    assert check_differentials(specific(f"{flagged}.", ALYSSON_FLAG)) == []


@pytest.mark.parametrize("status", ["i", "s", "u", "n", "a", "d"])
def test_r8_only_the_statuses_the_words_stand_for_back_them(status: str) -> None:
    payload = edited(PAYLOAD, TARKOWSKI_STATUS, status)
    sentence = specific("Tarkowski is not expected to play.", TARKOWSKI_STATUS)
    backed = PlayerStatus(status) in NOT_EXPECTED_TO_PLAY
    assert check(sentence, payload) == ([] if backed else [R8_PLAY])


def test_r8_fpls_own_words_about_the_player_may_be_repeated() -> None:
    """Constructed: news in these words, on a player whose status says nothing."""
    news = f"{HAALAND}/news"
    payload = edited(PAYLOAD, news, "Knock - Not expected to play")
    assert check(specific("Haaland is not expected to play.", news), payload) == []


@pytest.mark.parametrize(
    ("text", "refs"),
    [
        # No cited leaf carries it.
        ("Tarkowski is not expected to play.", [TARKOWSKI_FORM]),
        ("Haaland is not expected to play.", [f"{HAALAND}/status"]),
        # The leaf is about another player.
        ("Haaland is not expected to play, unlike Tarkowski.", [FORM, TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play, and nor is Haaland.", [FORM, TARKOWSKI_STATUS]),
        ("Haaland and Tarkowski are not expected to play.", [FORM, TARKOWSKI_STATUS]),
        ("Tarkowski is suspended; Haaland is not expected to play.", [FORM, TARKOWSKI_STATUS]),
        # A real prediction, beside it or made of the same words.
        ("Tarkowski is not expected to play and will lose his place.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play and won't keep his place.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play and he'll lose his place.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play and could lose his place.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play and is likely to miss out.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play and is going to lose out.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play but is expected to return.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play again.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play until the new year.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to play well.", [TARKOWSKI_STATUS]),
        *(
            (text, [TARKOWSKI_STATUS])
            for text in (
                # The prediction goes on.
                "Tarkowski is not expected to play and score.",
                "Tarkowski is not expected to play, score or assist.",
                "Tarkowski is not expected to play and keep a clean sheet.",
                "Tarkowski is not expected to play and miss the season.",
                # He is not whom it is said of.
                "Unlike Tarkowski, your other defenders are not expected to play.",
                "Tarkowski's replacement is not expected to play.",
                # The words around it say more than the fact.
                "For the rest of the season, Tarkowski is not expected to play.",
                "Tarkowski is not expected to play, this season or next.",
                "Tarkowski is not expected to play in GW13 and beyond.",
                "It is not true that Tarkowski is not expected to play.",
                # True, but not one of the shapes.
                "Tarkowski is not expected to play, so you could look at others.",
                "Tarkowski is suspended and not expected to play.",
                "Tarkowski is not expected to play; he is suspended.",
                "Tarkowski are not expected to play.",
                "Tarkowski is not expected to play?",
            )
        ),
        *(
            (text, [FORM, TARKOWSKI_STATUS])
            for text in (
                "Tarkowski is not expected to play; nor is Haaland.",
                "Tarkowski is not expected to play; the same goes for Haaland.",
                "Tarkowski is not expected to play; Haaland too.",
                "Haaland has form 3.8; like Tarkowski, he is not expected to play.",
                "Tarkowski (not expected to play); Haaland (not expected to play).",
            )
        ),
        ("Tarkowski is expected to play.", [TARKOWSKI_STATUS]),
        ("Tarkowski is not expected to start.", [TARKOWSKI_STATUS]),
    ],
)
def test_r8_not_expected_to_play_is_banned_everywhere_else(text: str, refs: list[str]) -> None:
    assert "R8" in rules(specific(text, *refs))


def test_r8_not_expected_to_play_needs_the_flagged_player_named() -> None:
    """The summary holds the words, but they are about Alysson."""
    rudoni = specific("Rudoni, at 2.1%, is not expected to play.", DIFFERENTIALS_SUMMARY)
    assert check_differentials(rudoni) == [R8_PLAY]
    nobody = specific("Of your 4 differentials, some are not expected to play.", ALYSSON_FLAG)
    assert R8_PLAY in check_differentials(nobody)
    tough = specific("Rudoni is not expected to play.", RUDONI_FLAG)
    assert check_differentials(tough) == [R8_PLAY]


def test_r8_not_expected_to_play_in_another_gameweek_is_banned() -> None:
    later = f"{TARKOWSKI}/fixtures/1/gameweek"
    for weeks in ("GW14", "GW13 or GW14"):
        text = f"Tarkowski is not expected to play in {weeks}."
        assert check(specific(text, TARKOWSKI_STATUS, later)) == [R8_PLAY]


def test_r8_not_expected_to_play_is_banned_in_a_general_sentence() -> None:
    assert rules(general("A flagged player is not expected to play.")) == ["R8"]
    cited = general("Tarkowski is not expected to play.", TARKOWSKI_STATUS)
    assert "R8" in rules(cited)


def test_r8_reports_each_group_once() -> None:
    text = (
        "Haaland is on a free transfer plan, a free transfer, and his price will rise tonight, "
        "guaranteed."
    )
    output = good_report()
    output["sentences"][4] = specific(text, f"{HAALAND}/web_name")
    details = [v.detail.split(" ")[0] for v in check_report(output) if v.rule == "R8"]
    assert details == ["free_transfer", "price_prediction", "date_time", "guarantee"]


def test_r8_applies_to_general_sentences() -> None:
    assert rules(general("A popular captain is guaranteed.")) == ["R8"]


def test_r8_month_needs_the_same_word_in_cited_news() -> None:
    news = f"{TARKOWSKI}/news"
    assert check(specific("Tarkowski is suspended until 13 Dec.", news)) == []
    assert check(specific("Tarkowski is suspended until 13 December.", news)) == [
        ("R8", "december")
    ]


def test_r8_expected_points_carry_fpls_label() -> None:
    ref = f"{HAALAND}/ep_next"
    assert rules(specific("Haaland has ep_next of 3.8.", ref)) == ["R8"]
    assert rules(specific("Haaland has 3.8 for FPL\u2019s expected points.", ref)) == []


def test_r8_expected_points_reached_through_the_verdict_carry_the_label() -> None:
    summary = "/strategies/captaincy/verdict/summary"
    text = "Your GW12 captain Haaland ranks 8 of 11 with 3.8"
    assert check_captaincy(specific(f"{text} expected points.", summary)) == [("R8", None)]
    assert check_captaincy(specific(f"{text} for FPL's expected points.", summary)) == []


# --------------------------------------------------------------------------- R9


@pytest.mark.parametrize(
    ("word", "ref", "wrong"),
    [
        ("João Pedro is injured.", f"{PEDRO}/status", f"{PEDRO}/form"),
        ("João Pedro is injured.", "/squad/flags/7", "/squad/flags/8"),
        ("João Pedro has an injury.", f"{PEDRO}/news", f"{PEDRO}/form"),
        ("Tarkowski is suspended.", f"{TARKOWSKI}/status", f"{TARKOWSKI}/form"),
        ("Tarkowski serves a suspension.", "/squad/flags/5", f"{TARKOWSKI}/form"),
        ("Rice is doubtful.", "/squad/players/13/status", "/squad/players/13/form"),
        ("Rice is a doubt.", "/squad/flags/3", "/squad/players/13/form"),
        ("Haaland is captain.", CAPTAIN, FORM),
        ("Tavernier is vice-captain.", f"{TAVERNIER}/is_vice_captain", None),
        ("Tarkowski is benched.", f"{TARKOWSKI}/squad_slot", f"{HAALAND}/squad_slot"),
        ("Haaland is a starter.", f"{HAALAND}/squad_slot", FORM),
        ("Haaland is starting.", f"{HAALAND}/squad_slot", FORM),
        ("Haaland is at home.", VENUE, f"{HAALAND}/fixtures/1/venue"),
        ("Haaland is away.", f"{HAALAND}/fixtures/1/venue", VENUE),
        (
            "De Cuyper gained managers.",
            "/squad/players/115/net_transfers_event",
            "/squad/players/115/web_name",
        ),
        ("Raya lost managers.", f"{RAYA}/net_transfers_event", f"{RAYA}/transfers_in_event"),
    ],
)
def test_r9_claim_words(word: str, ref: str, wrong: str | None) -> None:
    assert rules(specific(word, ref)) == []
    if wrong is not None:
        assert "R9" in rules(specific(word, wrong))


def test_r9_unavailable_and_ruled_out() -> None:
    status = f"{HAALAND}/status"
    unavailable = specific("Haaland is unavailable.", status)
    ruled_out = specific("Haaland is ruled out.", status)
    assert rules(unavailable) == rules(ruled_out) == ["R9"]
    assert rules(unavailable, edited(PAYLOAD, status, "u")) == []
    assert rules(ruled_out, edited(PAYLOAD, status, "n")) == []


def test_r9_vice_is_not_backed_by_the_captaincy() -> None:
    assert check(specific("Haaland is vice-captain.", CAPTAIN)) == [("R9", "vice-captain")]


def test_r9_captain_is_not_backed_by_the_vice_captaincy() -> None:
    vice = f"{TAVERNIER}/is_vice_captain"
    assert check(specific("Tavernier is captain.", vice)) == [("R9", "captain")]
    assert check(specific("Tavernier is vice captain.", vice)) == []


def test_r9_captain_is_not_backed_by_the_strategy_id() -> None:
    facts = "/strategies/captaincy/facts"
    assert check_captaincy(specific("Haaland is captain.", f"{facts}/captain/web_name")) == []
    assert check_captaincy(specific("Alysson is captain.", f"{facts}/options/0/web_name")) == [
        ("R9", "captain")
    ]


def test_r9_captain_is_not_backed_by_a_strategy_vice_captain_flag() -> None:
    payload = captaincy_payload()
    payload["strategies"]["captaincy"]["facts"]["options"][0]["is_vice_captain"] = True
    flag = "/strategies/captaincy/facts/options/0/is_vice_captain"
    assert check_captaincy(specific("Alysson is captain.", flag), payload) == [("R9", "captain")]
    assert check_captaincy(specific("Alysson is vice-captain.", flag), payload) == []


def test_r9_bench_is_backed_by_the_bench_count() -> None:
    assert check(specific("4 players sit on the bench.", "/counts/bench")) == []
    assert check(specific("11 players are on the bench.", "/counts/starters")) == [("R9", "bench")]


def test_r9_bench_count_does_not_bench_a_named_player() -> None:
    count, slot = "/counts/bench", f"{HAALAND}/squad_slot"
    named = specific("Haaland sits with the 4 on the bench.", count, slot)
    assert check(named) == [("R9", "bench")]
    benched = specific("Tarkowski sits with the 4 on the bench.", count, f"{TARKOWSKI}/squad_slot")
    assert check(benched) == []


CHIPS = "/squad/chips_available"


@pytest.mark.parametrize("name", ["Bench Boost", "bench boost", "BENCH-BOOST", "Bench\u2011Boost"])
def test_r9_chip_name_is_backed_by_its_code_in_a_cited_list(name: str) -> None:
    sentence = f"You have {name} available for GW13."
    assert check(specific(sentence, CHIPS), SYNTHETIC) == []
    assert check(specific(sentence, f"{CHIPS}/1"), SYNTHETIC) == []
    assert check(specific(sentence, f"{CHIPS}/0"), SYNTHETIC) != []  # the wildcard


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("Bench Boost", "bboost"),
        ("Triple Captain", "3xc"),
        ("triple-captain", "3xc"),
        ("Free Hit", "freehit"),
        ("free-hit", "freehit"),
        ("Wildcard", "wildcard"),
    ],
)
def test_r9_each_chip_name_needs_its_own_code(name: str, code: str) -> None:
    sentence = specific(f"{name} is available for GW13.", CHIPS)
    others = [chip for chip in ("wildcard", "freehit", "bboost", "3xc") if chip != code]
    token = name.casefold()
    assert check(sentence, edited(SYNTHETIC, CHIPS, [code])) == []
    assert check(sentence, edited(SYNTHETIC, CHIPS, others)) == [("R9", token)]
    assert check(sentence, edited(SYNTHETIC, CHIPS, [])) == [("R9", token)]


def test_r9_bench_count_does_not_back_the_bench_boost() -> None:
    count = specific("You have Bench Boost for the 4 players.", "/counts/bench")
    assert check(count) == [("R9", "bench boost")]


def test_r9_captaincy_does_not_back_the_triple_captain() -> None:
    assert check(specific("Haaland is your Triple Captain.", CAPTAIN)) == [("R9", "triple captain")]


def test_r9_chip_name_beside_the_word_it_contains() -> None:
    """The chip needs its code, and the player still needs his own slot."""
    text = "Tarkowski is on the bench and Bench Boost is available."
    slot = f"{TARKOWSKI}/squad_slot"
    assert check(specific(text, slot, CHIPS), SYNTHETIC) == []
    assert check(specific(text, slot), SYNTHETIC) == [("R9", "bench boost")]
    assert check(specific(text, f"{TARKOWSKI}/form", CHIPS), SYNTHETIC) == [("R9", "bench")]
    captain = "Haaland is captain and Triple Captain is available."
    chips = edited(SYNTHETIC, CHIPS, ["3xc"])
    assert check(specific(captain, CAPTAIN, CHIPS), chips) == []
    assert check(specific(captain, FORM, CHIPS), chips) == [("R9", "captain")]


def test_r9_chip_name_is_backed_by_a_strategy_leaf() -> None:
    """A chips strategy names its chip in a `name` leaf."""
    name = "/strategies/captaincy/facts/name"
    payload = edited(captaincy_payload(), name, "bboost")
    assert check_captaincy(specific("Bench Boost can wait past GW13.", name), payload) == []
    wrong = check_captaincy(specific("Free Hit can wait past GW13.", name), payload)
    assert wrong == [("R9", "free hit")]


CAPTAINCY_SUMMARY = "/strategies/captaincy/verdict/summary"
LABEL = ", whatever FPL's expected points say."  # rule R8: this verdict brings an `ep_next`


def captain_out(reason: str, words: str) -> Json:
    """The captaincy example when Haaland is not an option, and Tarkowski, who is fit here."""
    facts = "/strategies/captaincy/facts/captain"
    payload = edited(captaincy_payload(), f"{facts}/ineligible_reason", reason)
    verdict = payload["strategies"]["captaincy"]["verdict"]
    verdict["summary"] = f"Your GW12 captain Haaland is not a captain option ({words})."
    verdict["fact_refs"].append(f"{facts}/ineligible_reason")
    tarkowski = {"element_id": 229, "form": "1.0", "status": "a", "squad_slot": 2}
    payload["squad"]["players"]["229"] = tarkowski
    return payload


@pytest.mark.parametrize(
    ("reason", "words", "claim"),
    [
        ("status_i", "injured", "injured"),
        ("status_s", "suspended", "suspended"),
        ("status_u", "unavailable", "unavailable"),
        ("bench", "on your bench", "bench"),
    ],
)
def test_r9_why_the_captain_is_out_is_about_the_captain(
    reason: str, words: str, claim: str
) -> None:
    payload = captain_out(reason, words)
    repeated = f"Your GW12 captain Haaland is not a captain option ({words}){LABEL}"
    assert check_captaincy(specific(repeated, CAPTAINCY_SUMMARY), payload) == []
    other = specific(
        f"Tarkowski is {words}, with form 1.0{LABEL}", CAPTAINCY_SUMMARY, TARKOWSKI_FORM
    )
    assert check_captaincy(other, payload) == [("R9", claim)]


@pytest.mark.parametrize(
    ("reason", "words"),
    [
        ("status_n", "not in their team\u2019s squad list"),
        ("blank", "without a fixture in gameweek 13"),
    ],
)
def test_the_other_reasons_may_be_repeated(reason: str, words: str) -> None:
    payload = captain_out(reason, words)
    repeated = f"Your GW12 captain Haaland is not a captain option ({words}){LABEL}"
    assert check_captaincy(specific(repeated, CAPTAINCY_SUMMARY), payload) == []


def test_r9_a_reason_backs_its_own_word_only() -> None:
    payload = captain_out("status_i", "injured")
    wrong = specific(f"Haaland is suspended for GW13{LABEL}", CAPTAINCY_SUMMARY)
    assert check_captaincy(wrong, payload) == [("R9", "suspended")]


def chips_payload() -> Json:
    """The chips worked example of the strategies design, and Haaland, who is not my captain."""
    facts = "/strategies/chips/facts"
    names = ["3xc", "bboost", "freehit", "wildcard"]
    refs = ["chips_count", *(f"chips_available/{index}/name" for index in range(len(names)))]
    return {
        "gameweek": 13,
        "squad": {"players": {"411": {"element_id": 411, "form": "3.8", "is_captain": False}}},
        "strategies": {
            "chips": {
                "facts": {
                    "chips_count": len(names),
                    "chips_available": [{"name": name} for name in names],
                },
                "verdict": {
                    "strategy_id": "chips",
                    "outcome": "on_track",
                    "summary": "You have 4 chips available: Triple Captain, Bench Boost, "
                    "Free Hit, Wildcard.",
                    "fact_refs": [f"{facts}/{ref}" for ref in refs],
                },
            }
        },
    }


def check_chips(sentence: Json, payload: Json | None = None) -> Found:
    output = good_strategy() | {"strategy_id": "chips", "application": [sentence] * 2}
    violations = validate(output, payload or chips_payload(), CATALOGUE, "strategy", "chips")
    return [(v.rule, token(v)) for v in violations if v.sentence_index == 2]


CHIPS_SUMMARY = "/strategies/chips/verdict/summary"


def test_a_chips_verdict_may_be_repeated_word_for_word() -> None:
    text = chips_payload()["strategies"]["chips"]["verdict"]["summary"]
    assert check_chips(specific(text, CHIPS_SUMMARY)) == []
    three = specific("You have 3 chips available.", CHIPS_SUMMARY)
    assert check_chips(three) == [("R6", "3")]


def test_a_chip_name_in_a_verdict_needs_its_own_code() -> None:
    """The words of the summary do not back a chip; the cited code does."""
    names = "/strategies/chips/facts/chips_available/0/name"
    payload = edited(chips_payload(), names, "wildcard")
    sentence = specific("Triple Captain is 1 of your 4 chips.", CHIPS_SUMMARY)
    assert ("R9", "triple captain") in check_chips(sentence, payload)


def test_r9_a_chip_name_in_cited_text_does_not_back_the_captain() -> None:
    """The Triple Captain of the chips verdict says nothing about who wears the armband."""
    captain = specific("Haaland is your captain, with form 3.8.", CHIPS_SUMMARY, FORM)
    assert check_chips(captain) == [("R9", "captain")]


def test_a_template_verdict_may_be_repeated_with_its_threshold() -> None:
    summary = f"{TEMPLATE}/verdict/summary"
    for threshold, found in (("25.0", []), ("25", []), ("30.0", [("R6", "30.0%")])):
        output = good_strategy()
        output["application"][0] = specific(
            f"You own 7 of the 15 template players (owned by at least {threshold}% of all "
            "managers).",
            summary,
        )
        assert [(v.rule, token(v)) for v in check_strategy(output)] == found


def test_r9_direction_must_match_the_sign() -> None:
    net = f"{RAYA}/net_transfers_event"
    assert check(specific("Raya net transfers are up, with 19999.", net)) == [("R9", "up")]
    assert check(specific("Raya net transfers are down, with 19999.", net)) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Haaland is injured with form 3.8.", "injured"), ("Haaland is on the bench.", "bench")],
)
def test_r9_design_examples(text: str, expected: str) -> None:
    assert check(specific(text, FORM, f"{HAALAND}/squad_slot")) == [("R9", expected)]


# --------------------------------------------------------------------------- the whole


def test_violations_are_ordered_and_repeatable() -> None:
    output: Json = good_report() | {"gameweek": 12}
    output["sentences"][1] = specific("Palmer then Wirtz have form 9.1 and 8.2.", FORM)
    output["sentences"][0] = specific("Haaland's form is 4.6.", FORM)
    violations = check_report(output)
    assert [(v.rule, v.sentence_index, token(v)) for v in violations] == [
        ("R7", None, None),
        ("R6", 0, "4.6"),
        ("R4", 1, "palmer"),
        ("R4", 1, "wirtz"),
        ("R4b", 1, None),
        ("R6", 1, "9.1"),
        ("R6", 1, "8.2"),
    ]
    assert check_report(output) == violations


def test_long_digit_runs_are_violations_not_errors() -> None:
    digits = "9" * 5_000
    assert "R7" in rules(specific(f"Haaland plays at home in GW{digits}.", VENUE))
    assert "R6" in rules(specific(f"Haaland has form {digits}.", FORM))
    assert "R6" in rules(specific(f"Haaland costs £{digits}.9m.", f"{HAALAND}/now_cost"))
    assert rules(specific("Haaland has form 3.8.", FORM, f"/squad/flags/{digits}")) == ["R2"]
    output = good_report() | {"gameweek": 10**5_000}
    assert [(v.rule, v.sentence_index) for v in check_report(output)] == [("R7", None)]


HOSTILE = (
    *(
        "\x00",
        "\t",
        "\n",
        "\x1b",
        "\x85",
        "\u00ad",
        "\u200b",
        "\u200d",
        "\u2028",
        "\u202e",
        "\ufeff",
    ),
    *(
        "\uff11\uff12",
        "\u0663",
        "\u00b2",
        "\u00bd",
        "\u2163",
        "\u0131",
        "\u017f",
        "\u212a",
        "\u1e9e",
        "\u0130",
    ),
    *("\u0410", "\u03b1", "\u4e2d", "\u05d0", "\u0301", "\u034f", "\ufe0f", "\U0001f600", "\ud800"),
    *(
        "GW",
        "Game week ",
        "GW f\u0131ve",
        "\u00a3",
        ".5",
        "1,2345",
        "%",
        "18k",
        "15:00",
        "3rd",
        "£15.7m",
    ),
    *(
        "Haaland",
        "Bruno G. ",
        "LEE",
        "vice-",
        "captain",
        "bench",
        "up",
        " ",
        ". ",
        "'",
        "<",
        "~",
        "/",
    ),
    *("9" * 5_000, "x" * 5_000, "0" * 5_000),
)


def test_hostile_text_never_raises_and_hidden_characters_never_pass() -> None:
    chance = random.Random(20261222)  # noqa: S311

    def hostile(prefix: str = "") -> str:
        return prefix + "".join(chance.choices(HOSTILE, k=chance.randint(1, 6)))

    for _ in range(80):
        output = good_report()
        texts = [hostile("Haaland has form 3.8 "), hostile()]
        kinds = [chance.choice(["specific", "general"]) for _ in texts]
        output["sentences"][1:3] = [
            {"text": text, "kind": kind, "fact_refs": [FORM, hostile("/squad/flags/"), hostile()]}
            for text, kind in zip(texts, kinds, strict=True)
        ]
        flagged = {v.sentence_index for v in check_report(output)}
        for index, text in enumerate(texts, start=1):
            if any(unicodedata.category(c) in ("Cc", "Cf") for c in text):
                assert index in flagged, ascii(text)
        output[hostile()] = hostile()
        assert check_report(output)
        for character in "\x00\x1b\u00ad\u200b\u202e\ufeff":
            at = chance.randint(0, 22)
            clean = "Haaland's form is 3.8."
            assert "R1" in rules(specific(clean[:at] + character + clean[at:], FORM))


def test_validate_leaves_its_inputs_alone() -> None:
    output, payload = good_report(), copy.deepcopy(PAYLOAD)
    check_report(output, payload)
    assert (output, payload) == (good_report(), PAYLOAD)


def test_module_imports_nothing_that_does_io() -> None:
    tree = ast.parse(Path(grounding.__file__).read_text(encoding="utf-8"))
    imported = {
        name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else [alias.name for alias in node.names]
        )
    }
    allowed = {"collections", "dataclasses", "decimal", "functools", "re", "typing", "unicodedata"}
    assert imported <= allowed | {"pydantic"}


def test_worked_numbers_are_the_cited_ones() -> None:
    """The figures the cases above rely on, read from the payload."""
    haaland = PAYLOAD["squad"]["players"]["411"]
    assert Decimal(haaland["form"]) == Decimal(haaland["ep_next"]) == Decimal("3.8")
    assert (haaland["now_cost"], haaland["transfers_in_event"]) == (157, 18_554)
