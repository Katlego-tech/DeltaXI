"""Record real FPL responses as test fixtures, with every personal name replaced.

    uv run python scripts/record_fixtures.py --entry <id> --league <id> [--gw <finished gameweek>]

Requests go out one at a time. Everything is held in memory until the whole recording has
succeeded, so a failure leaves the previous fixtures alone and no real name ever reaches the disk.
"""

import argparse
import json
import random
import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

BASE_URL = "https://fantasy.premierleague.com/api/"
USER_AGENT = "DeltaXI/dev personal-fpl-helper"
TIMEOUT_SECONDS = 10.0
GAP_SECONDS = (0.150, 0.250)
PAGE_SIZE = 50
MAX_LEAGUE_ENTRIES = 100
OUTPUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "fpl"

CHIP_NAMES = {"wildcard", "freehit", "bboost", "3xc"}

# Text written by FPL, not by a person.
KEPT_TEXT = {
    "active_chip",
    "code_privacy",
    "created",
    "detail",
    "joined_time",
    "knockout_name",
    "last_updated_data",
    "league_type",
    "overall_rank_percentage",
    "player_region_iso_code_long",
    "player_region_iso_code_short",
    "player_region_name",
    "rank_percentage",
    "scoring",
    "season_name",
    "time",
}
# A manager's own kit design and badge image.
REMOVED_TEXT = {"kit", "club_badge_src"}
# Name key -> the key beside it that holds the id, and the pseudonym.
NAMES = {
    "entry_name": ("entry", "Team {}"),
    "player_name": ("entry", "Manager {}"),
    "entry_1_name": ("entry_1_entry", "Team {}"),
    "entry_1_player_name": ("entry_1_entry", "Manager {}"),
    "entry_2_name": ("entry_2_entry", "Team {}"),
    "entry_2_player_name": ("entry_2_entry", "Manager {}"),
}


class RecordingError(Exception):
    """The recording cannot go on. Never carries a value from a response, which may be a name."""


def pseudonymise(body: Any) -> Any:
    """A copy of an entry, league or picks response with every personal text replaced.

    Pseudonyms come from the numeric id beside the name, so one person has one name everywhere.
    Text under a key this module does not know is refused rather than let through.
    """
    if isinstance(body, dict):
        return {key: _pseudonymise_field(key, value, body) for key, value in body.items()}
    if isinstance(body, list):
        return [pseudonymise(item) for item in body]
    if isinstance(body, str):
        raise RecordingError("text outside an object: cannot tell whether it is personal")
    return body


def _pseudonymise_field(key: str, value: Any, owner: dict[str, Any]) -> Any:
    if not isinstance(value, str):
        return pseudonymise(value)
    if key in KEPT_TEXT:
        return value
    if key in REMOVED_TEXT:
        return None
    if key in NAMES:
        id_key, pseudonym = NAMES[key]
        return pseudonym.format(_id_beside(key, owner, id_key))
    if key == "player_first_name":
        return "Manager"
    if key == "player_last_name":
        return str(_id_beside(key, owner, "entry" if "entry" in owner else "id"))
    if key == "short_name" and "league_type" in owner:
        return value if owner["league_type"] == "s" else None  # FPL names its own leagues
    if key == "name":
        if "league_type" in owner:
            return f"League {_id_beside(key, owner, 'id')}"
        if "player_first_name" in owner:
            return f"Team {_id_beside(key, owner, 'id')}"
        if value in CHIP_NAMES:
            return value
    raise RecordingError(f"unknown text field {key!r}: decide whether it is personal")


def _id_beside(key: str, owner: dict[str, Any], id_key: str) -> int:
    identifier = owner.get(id_key)
    if not isinstance(identifier, int):
        raise RecordingError(f"{key!r} has no {id_key!r} beside it to take a pseudonym from")
    return identifier


def pseudonymise_contests(bootstrap: dict[str, Any]) -> dict[str, Any]:
    """Bootstrap is public football data, except that some contest leagues are named for people."""
    contests = [
        {**contest, "name": f"League {contest['league']}", "slug": f"league-{contest['league']}"}
        for contest in bootstrap["contests"]
    ]
    return {**bootstrap, "contests": contests}


class Recorder:
    """Fetches one response at a time and keeps what the manifest reports about each."""

    def __init__(self, client: httpx.Client, sleep: Callable[[float], None] = time.sleep) -> None:
        self._client = client
        self._sleep = sleep
        self.requests: list[dict[str, Any]] = []

    def get(self, file: str, path: str, *, expect: int = 200) -> Any:
        if self.requests:
            self._sleep(random.uniform(*GAP_SECONDS))  # noqa: S311  (politeness, not security)
        fetched_at = datetime.now(UTC)
        started = time.perf_counter()
        response = self._client.get(
            BASE_URL + path, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS
        )
        latency = time.perf_counter() - started
        if response.status_code != expect:
            raise RecordingError(f"{path} answered {response.status_code}, expected {expect}")
        self.requests.append(
            {
                "file": file,
                "path": path,
                "status": response.status_code,
                "fetched_at": fetched_at.isoformat(timespec="milliseconds"),
                "latency_ms": round(latency * 1000),
            }
        )
        return response.json()


def record(recorder: Recorder, *, entry: int, league: int, gameweek: int | None) -> dict[str, Any]:
    """Every fixture by file name, already pseudonymised, plus `manifest.json`."""
    files: dict[str, Any] = {}

    bootstrap = recorder.get("bootstrap-static.json", "bootstrap-static/")
    files["bootstrap-static.json"] = pseudonymise_contests(bootstrap)
    current, finished = _choose_gameweeks(bootstrap["events"], gameweek)
    files["fixtures.json"] = recorder.get("fixtures.json", "fixtures/")

    def add(file: str, path: str, *, expect: int = 200) -> Any:
        files[file] = pseudonymise(recorder.get(file, path, expect=expect))
        return files[file]

    add("entry_0_404.json", "entry/0/", expect=404)
    add(f"entry_{entry}.json", f"entry/{entry}/")
    add(f"entry_{entry}_history.json", f"entry/{entry}/history/")
    add(f"entry_{entry}_transfers.json", f"entry/{entry}/transfers/")

    entries: list[int] = []
    page, has_next = 0, True
    while has_next:
        page += 1
        path = f"leagues-classic/{league}/standings/?page_standings={page}"
        standings = add(f"standings_{league}_p{page}.json", path)["standings"]
        entries += [row["entry"] for row in standings["results"]]
        has_next = standings["has_next"]
        if len(entries) > MAX_LEAGUE_ENTRIES:
            raise RecordingError(f"league {league} has over {MAX_LEAGUE_ENTRIES} entries")
    if len(entries) <= PAGE_SIZE:
        raise RecordingError(f"league {league} has {len(entries)} entries, which is only one page")

    wanted = dict.fromkeys([(entry, current), (entry, finished), *((e, finished) for e in entries)])
    picks = {f"picks_{who}_gw{gw}.json": f"entry/{who}/event/{gw}/picks/" for who, gw in wanted}
    for file, path in picks.items():
        add(file, path)

    latencies = [item["latency_ms"] for item in recorder.requests if item["file"] in picks]
    files["manifest.json"] = {
        "source": BASE_URL,
        "note": "Recorded responses. Names of people, teams and leagues are pseudonyms made "
        "from ids; manager kits and badge images are set to null.",
        "entry": entry,
        "league": league,
        "league_entries": len(entries),
        "current_gameweek": current,
        "finished_gameweek": finished,
        "request_count": len(recorder.requests),
        "picks_latency_ms": {
            "count": len(latencies),
            "median": statistics.median(latencies),
            "min": min(latencies),
            "max": max(latencies),
        },
        "files_with_automatic_subs": [file for file in picks if files[file]["automatic_subs"]],
        "files": recorder.requests,
    }
    return files


def _choose_gameweeks(events: list[dict[str, Any]], requested: int | None) -> tuple[int, int]:
    """The gameweek whose deadline passed last, and the finished one to record the league for."""
    now = datetime.now(UTC)
    current = max(e["id"] for e in events if datetime.fromisoformat(e["deadline_time"]) <= now)
    finished = [event["id"] for event in events if event["finished"]]
    if requested is not None and requested not in finished:
        raise RecordingError(f"gameweek {requested} is not finished")
    return current, max(finished) if requested is None else requested


def write(files: dict[str, Any], directory: Path) -> None:
    """Replace the recordings in `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("*.json"):
        old.unlink()
    for name, body in files.items():
        if name == "manifest.json":
            text = json.dumps(body, indent=2)
        else:
            text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        (directory / name).write_text(text + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Record FPL responses as test fixtures.")
    parser.add_argument("--entry", type=int, required=True, help="FPL entry id")
    parser.add_argument("--league", type=int, required=True, help="private league, 51-100 entries")
    parser.add_argument("--gw", type=int, help="finished gameweek (default: the latest)")
    arguments = parser.parse_args()
    with httpx.Client() as client:
        files = record(
            Recorder(client),
            entry=arguments.entry,
            league=arguments.league,
            gameweek=arguments.gw,
        )
    write(files, OUTPUT)
    manifest = files["manifest.json"]
    print(json.dumps({key: value for key, value in manifest.items() if key != "files"}, indent=2))


if __name__ == "__main__":
    main()
