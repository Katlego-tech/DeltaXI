"""The fixture recorder: names are replaced before writing, and FPL is asked politely."""

import copy
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts.record_fixtures import (
    MAX_LEAGUE_ENTRIES,
    USER_AGENT,
    Recorder,
    RecordingError,
    pseudonymise,
    pseudonymise_contests,
    record,
)

FIXTURES = Path(__file__).parent / "fixtures" / "fpl"

ENTRY: dict[str, Any] = {
    "id": 11,
    "joined_time": "2026-07-23T12:08:08.754641Z",
    "player_first_name": "Real",
    "player_last_name": "Person",
    "player_region_name": "England",
    "name": "Real Team",
    "kit": '{"kit_shirt_logo": "typed"}',
    "club_badge_src": "https://badges.test/11.png",
    "last_deadline_bank": 29,
    "leagues": {
        "classic": [
            {"id": 71, "name": "Real League", "short_name": None, "league_type": "x"},
            {"id": 1, "name": "Overall", "short_name": "overall", "league_type": "s"},
        ],
        "h2h": [{"id": 72, "name": "Real H2H", "short_name": "real-slug", "league_type": "x"}],
        "cup_matches": [
            {
                "id": 9,
                "entry_1_entry": 11,
                "entry_1_name": "Real Team",
                "entry_1_player_name": "Real Person",
                "entry_1_points": 114,
                "entry_2_entry": 12,
                "entry_2_name": "Other Team",
                "entry_2_player_name": "Other Person",
                "entry_2_points": 63,
                "knockout_name": "Final",
                "winner": None,
            }
        ],
    },
}
STANDINGS: dict[str, Any] = {
    "league": {"id": 71, "name": "Real League", "league_type": "x", "code_privacy": "p"},
    "new_entries": {
        "results": [
            {
                "entry": 13,
                "entry_name": "New Team",
                "player_first_name": "New",
                "player_last_name": "Person",
            }
        ]
    },
    "standings": {
        "has_next": False,
        "page": 1,
        "results": [
            {
                "entry": 11,
                "entry_name": "Real Team",
                "player_name": "Real Person",
                "club_badge_src": "https://badges.test/11.png",
                "rank": 1,
                "total": 1152,
            }
        ],
    },
}


def leaves(node: Any, key: str = "") -> Iterator[tuple[str, Any]]:
    """Every scalar in a JSON document with the key it sits under."""
    if isinstance(node, dict):
        for name, value in node.items():
            yield from leaves(value, name)
    elif isinstance(node, list):
        for value in node:
            yield from leaves(value, key)
    else:
        yield key, node


def test_names_are_replaced_in_an_entry() -> None:
    result = pseudonymise(ENTRY)
    assert (result["player_first_name"], result["player_last_name"]) == ("Manager", "11")
    assert result["name"] == "Team 11"
    assert (result["kit"], result["club_badge_src"]) == (None, None)
    assert [league["name"] for league in result["leagues"]["classic"]] == ["League 71", "League 1"]
    assert result["leagues"]["h2h"][0]["name"] == "League 72"
    [match] = result["leagues"]["cup_matches"]
    assert (match["entry_1_name"], match["entry_1_player_name"]) == ("Team 11", "Manager 11")
    assert (match["entry_2_name"], match["entry_2_player_name"]) == ("Team 12", "Manager 12")


def test_names_are_replaced_in_standings() -> None:
    result = pseudonymise(STANDINGS)
    assert result["league"]["name"] == "League 71"
    [row] = result["standings"]["results"]
    assert (row["entry_name"], row["player_name"]) == ("Team 11", "Manager 11")
    assert row["club_badge_src"] is None
    [new] = result["new_entries"]["results"]
    assert new["entry_name"] == "Team 13"
    assert (new["player_first_name"], new["player_last_name"]) == ("Manager", "13")


@pytest.mark.parametrize("body", [ENTRY, STANDINGS])
def test_nothing_personal_is_left(body: Any) -> None:
    text = json.dumps(pseudonymise(body))
    for typed in ("Real", "Person", "Other", "New", "typed", "slug", "badges.test"):
        assert typed not in text


@pytest.mark.parametrize("depth", [0, 1, 5])
def test_names_are_replaced_at_any_depth(depth: int) -> None:
    body: Any = {"entry": 11, "player_name": "Real Person"}
    for _ in range(depth):
        body = {"wrapper": [body]}
    assert "Real Person" not in json.dumps(pseudonymise(body))


@pytest.mark.parametrize("body", [ENTRY, STANDINGS])
def test_everything_but_text_is_untouched(body: Any) -> None:
    original = copy.deepcopy(body)
    before, after = list(leaves(body)), list(leaves(pseudonymise(body)))
    assert body == original
    assert [key for key, _ in after] == [key for key, _ in before]
    kept = [(b, a) for (_, b), (_, a) in zip(before, after, strict=True) if not isinstance(b, str)]
    assert kept
    assert all(b == a and type(b) is type(a) for b, a in kept)


def test_facts_that_are_text_are_kept() -> None:
    result = pseudonymise(ENTRY)
    assert result["joined_time"] == ENTRY["joined_time"]
    assert result["player_region_name"] == "England"
    assert result["leagues"]["classic"][1]["short_name"] == "overall"
    chips = {"chips": [{"name": "3xc", "event": 4, "time": "2026-09-04T17:20:23.238029Z"}]}
    assert pseudonymise(chips) == chips


@pytest.mark.parametrize("body", [ENTRY, STANDINGS])
def test_the_mapping_is_stable(body: Any) -> None:
    once = pseudonymise(body)
    assert pseudonymise(body) == once
    assert pseudonymise(once) == once


@pytest.mark.parametrize(
    "body",
    [
        {"motto": "typed by a person"},
        {"notes": ["typed by a person"]},
        {"name": "typed by a person"},
        {"player_name": "typed by a person"},
    ],
    ids=["unknown key", "text in a list", "name of nothing known", "name without an id"],
)
def test_text_it_does_not_know_stops_the_recording(body: Any) -> None:
    with pytest.raises(RecordingError) as raised:
        pseudonymise(body)
    assert "typed by a person" not in str(raised.value)


def test_bootstrap_contests_lose_their_league_names_and_nothing_else_changes() -> None:
    bootstrap = {
        "contests": [{"id": 3, "name": "Real FF League", "slug": "real-person", "league": 99}],
        "elements": [{"id": 1, "web_name": "Footballer"}],
    }
    assert pseudonymise_contests(bootstrap) == {
        "contests": [{"id": 3, "name": "League 99", "slug": "league-99", "league": 99}],
        "elements": [{"id": 1, "web_name": "Footballer"}],
    }


class FakeFpl:
    """A small FPL behind httpx's mock transport."""

    def __init__(self, league_size: int = 51) -> None:
        self.league_size = league_size
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/")
        if path == "entry/0/":
            return httpx.Response(404, json={"detail": "No Entry matches the given query."})
        return httpx.Response(200, json=self.body(path, request.url.params))

    def body(self, path: str, params: httpx.QueryParams) -> Any:
        if path == "bootstrap-static/":
            events = [
                {"id": 1, "deadline_time": "2020-01-01T00:00:00Z", "finished": True},
                {"id": 2, "deadline_time": "2020-01-08T00:00:00Z", "finished": False},
                {"id": 3, "deadline_time": "2999-01-01T00:00:00Z", "finished": False},
            ]
            return {"events": events, "contests": []}
        if path == "entry/11/":
            return ENTRY
        if path.startswith("leagues-classic/"):
            page = int(params["page_standings"])
            entries = range(11, 11 + self.league_size)[(page - 1) * 50 : page * 50]
            results = [
                {"entry": e, "entry_name": "Real Team", "player_name": "Real Person"}
                for e in entries
            ]
            standings = {
                "has_next": page * 50 < self.league_size,
                "page": page,
                "results": results,
            }
            return {"league": STANDINGS["league"], "standings": standings}
        if path.endswith("/picks/"):
            subs = [{"element_in": 1, "element_out": 2}] if path.startswith("entry/12/") else []
            return {"automatic_subs": subs, "picks": []}
        return []


def run(fpl: FakeFpl, gameweek: int | None = None) -> tuple[dict[str, Any], list[float]]:
    waits: list[float] = []
    with httpx.Client(transport=httpx.MockTransport(fpl)) as client:
        files = record(Recorder(client, waits.append), entry=11, league=71, gameweek=gameweek)
    return files, waits


def test_recording() -> None:
    fpl = FakeFpl()
    files, waits = run(fpl)
    manifest = files.pop("manifest.json")

    picks = {f"picks_{entry}_gw1.json" for entry in range(11, 62)} | {"picks_11_gw2.json"}
    others = {
        "bootstrap-static.json",
        "fixtures.json",
        "entry_11.json",
        "entry_11_history.json",
        "entry_11_transfers.json",
        "entry_0_404.json",
        "standings_71_p1.json",
        "standings_71_p2.json",
    }
    assert set(files) == picks | others
    assert "Real" not in json.dumps([files, manifest])

    assert (manifest["current_gameweek"], manifest["finished_gameweek"]) == (2, 1)
    assert manifest["league_entries"] == 51
    assert manifest["request_count"] == len(fpl.requests) == len(files)
    assert {item["file"] for item in manifest["files"]} == set(files)
    assert manifest["files_with_automatic_subs"] == ["picks_12_gw1.json"]
    assert manifest["picks_latency_ms"]["count"] == len(picks)

    assert len(waits) == len(fpl.requests) - 1
    assert all(0.150 <= wait <= 0.250 for wait in waits)
    assert {request.headers["user-agent"] for request in fpl.requests} == {USER_AGENT}
    assert USER_AGENT == "DeltaXI/dev personal-fpl-helper"


@pytest.mark.parametrize("size", [50, MAX_LEAGUE_ENTRIES + 1])
def test_a_league_of_the_wrong_size_is_refused_before_its_picks(size: int) -> None:
    fpl = FakeFpl(league_size=size)
    with pytest.raises(RecordingError, match="entries"):
        run(fpl)
    assert not any(request.url.path.endswith("/picks/") for request in fpl.requests)


@pytest.mark.parametrize("gameweek", [2, 3, 99])
def test_a_gameweek_that_is_not_finished_is_refused(gameweek: int) -> None:
    fpl = FakeFpl()
    with pytest.raises(RecordingError, match="not finished"):
        run(fpl, gameweek)
    assert len(fpl.requests) == 1


def test_an_unexpected_status_stops_the_recording() -> None:
    with (
        httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client,
        pytest.raises(RecordingError, match="503"),
    ):
        record(Recorder(client, lambda _: None), entry=11, league=71, gameweek=None)


# --- the committed recordings ---

PSEUDONYMS = {
    "entry_name": r"Team \d+",
    "entry_1_name": r"Team \d+",
    "entry_2_name": r"Team \d+",
    "player_name": r"Manager \d+",
    "entry_1_player_name": r"Manager \d+",
    "entry_2_player_name": r"Manager \d+",
    "player_first_name": r"Manager",
    "player_last_name": r"\d+",
    "name": r"(Team|League) \d+|wildcard|freehit|bboost|3xc",
}


def recorded() -> dict[str, Any]:
    return {path.name: json.loads(path.read_text()) for path in sorted(FIXTURES.glob("*.json"))}


def test_no_recording_holds_a_real_name() -> None:
    files = recorded()
    del files["manifest.json"], files["fixtures.json"]
    bootstrap = files.pop("bootstrap-static.json")
    assert bootstrap["contests"]
    assert all(re.fullmatch(r"League \d+", contest["name"]) for contest in bootstrap["contests"])
    assert all(re.fullmatch(r"league-\d+", contest["slug"]) for contest in bootstrap["contests"])

    checked = 0
    for name, body in files.items():
        for key, value in leaves(body):
            if key in ("club_badge_src", "kit"):
                assert value is None, (name, key)
            if key in PSEUDONYMS and value is not None:
                assert re.fullmatch(PSEUDONYMS[key], value), (name, key)
                checked += 1
        assert pseudonymise(body) == body, name  # also refuses any text field it does not know
    assert checked > 100


def test_the_recordings_belong_together() -> None:
    files = recorded()
    manifest = files.pop("manifest.json")
    assert {item["file"] for item in manifest["files"]} == set(files)

    league, gameweek = manifest["league"], manifest["finished_gameweek"]
    pages = [body for name, body in files.items() if name.startswith(f"standings_{league}_p")]
    assert [page["standings"]["has_next"] for page in pages] == [True] * (len(pages) - 1) + [False]
    entries = [row["entry"] for page in pages for row in page["standings"]["results"]]
    assert len(entries) == len(set(entries)) == manifest["league_entries"]
    assert 50 < len(entries) <= MAX_LEAGUE_ENTRIES
    for entry in [*entries, manifest["entry"]]:
        picks = files[f"picks_{entry}_gw{gameweek}.json"]
        assert len(picks["picks"]) == 15
        assert picks["entry_history"]["event"] == gameweek
    assert f"picks_{manifest['entry']}_gw{manifest['current_gameweek']}.json" in files
    assert files["entry_0_404.json"] == {"detail": "No Entry matches the given query."}
