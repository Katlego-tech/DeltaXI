"""The check that undoing FPL's substitutions gives back the lineup recorded at the deadline."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fake_fpl import FakeFpl, make_client, ok
from redis.asyncio import Redis
from scripts.check_deadline_lineup import Checked, compare, describe, open_read_only
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import col, delete, update
from sqlmodel.ext.asyncio.session import AsyncSession
from test_ingest_entry import ENTRY, HISTORY, SUBSTITUTED, TRANSFERS, Refresh
from test_ingest_entry import refresh as refresh  # a fixture
from test_lineup import FINISHED, POSITIONS, TWO_SUBSTITUTIONS
from test_lineup import SUBSTITUTED as SUBSTITUTED_RESPONSES

from app.db import open_session
from app.fpl_client import USER_AGENT, EntryPicksResponse, Pick
from app.ingest.lineup import deadline_lineup
from app.models import Fixture, GameweekPick, IngestionRun
from scripts import check_deadline_lineup as script

SENT = FINISHED[TWO_SUBSTITUTIONS]
AT_THE_DEADLINE = deadline_lineup(SENT, POSITIONS)  # checked by hand in test_lineup
STORED_AT = datetime(2026, 12, 12, 13, 31, tzinfo=UTC)
PATH = "entry/1/event/15/picks/"


def changed(slot: int, **changes: Any) -> list[Pick]:
    return [
        pick.model_copy(update=changes) if pick.position == slot else pick
        for pick in AT_THE_DEADLINE
    ]


def checked(differences: dict[int, list[str]] | None = None, **changes: Any) -> Checked:
    values = {"substitutions": 2, "restored": True, "stored_at": STORED_AT, "requests": 1}
    return Checked(differences=differences or {}, **{**values, **changes})


# --- The comparison ---


def test_equal_lineups_have_no_difference_whatever_their_order() -> None:
    assert compare(AT_THE_DEADLINE, AT_THE_DEADLINE[::-1]) == {}


def test_a_wrong_field_is_named_with_its_slot() -> None:
    assert compare(changed(12, multiplier=1), AT_THE_DEADLINE) == {
        12: ["multiplier stored 1, restored 0"]
    }
    assert compare(changed(2, is_captain=True, is_vice_captain=True), AT_THE_DEADLINE) == {
        2: ["is_captain stored True, restored False", "is_vice_captain stored True, restored False"]
    }


def test_two_players_who_changed_slots_are_letters() -> None:
    swapped = [
        pick.model_copy(update={"position": {4: 5, 5: 4}.get(pick.position, pick.position)})
        for pick in AT_THE_DEADLINE
    ]
    assert compare(swapped, AT_THE_DEADLINE) == {
        4: ["stored player A, restored player B"],
        5: ["stored player B, restored player A"],
    }


@pytest.mark.parametrize("name", SUBSTITUTED_RESPONSES)
def test_what_fpl_sends_after_substitutions_is_not_the_deadline_lineup(name: str) -> None:
    """Without the restoration the check would fail on every one of these."""
    sent = SUBSTITUTED_RESPONSES[name]
    assert compare(deadline_lineup(sent, POSITIONS), sent.picks)


# --- The output ---


def test_the_output_of_an_equal_lineup() -> None:
    assert describe(15, checked()) == (
        "Gameweek 15: stored 2026-12-12 13:31 UTC, compared with FPL's answer of now (1 request).\n"
        "FPL had made 2 automatic substitutions, which were undone.\n"
        "15 of 15 slots equal"
    )


def test_the_output_of_a_different_lineup() -> None:
    differences = {5: ["stored player A, restored player B"], 12: ["a", "b"]}
    assert describe(15, checked(differences)).splitlines()[2:] == [
        "13 of 15 slots equal",
        "slot 5: stored player A, restored player B",
        "slot 12: a",
        "slot 12: b",
    ]


def test_without_substitutions_the_check_says_it_proved_nothing() -> None:
    output = describe(15, checked(substitutions=0, restored=False))
    assert "FPL had made no substitutions; nothing was restored" in output
    assert "proves nothing" in output


def test_a_moved_armband_without_substitutions_is_a_restoration() -> None:
    output = describe(15, checked(substitutions=0))
    assert "FPL had made no substitutions, but had moved the captain's multiplier" in output
    assert "proves nothing" not in output


# --- The whole check ---

type Run = Callable[..., Awaitable[int]]


@pytest.fixture
async def recorded_lineup(refresh: Refresh, fpl: FakeFpl) -> None:
    """The entry refresh of a minute after the deadline of GW15, before FPL substituted anyone."""
    at_the_deadline = {
        **SUBSTITUTED,
        "picks": [pick.model_dump() for pick in AT_THE_DEADLINE],
        "automatic_subs": [],
    }
    fpl.queue = [ok(ENTRY), ok(HISTORY), ok(at_the_deadline), ok(TRANSFERS)]
    run = await refresh(earlier=fpl.clock.utc_now() - STORED_AT)
    assert (run.status, run.gameweek) == ("complete", 15)
    fpl.requests.clear()


@pytest.fixture
def run(environment: pytest.MonkeyPatch, fpl: FakeFpl, redis: Redis) -> Run:
    environment.setattr(script, "FplClient", lambda cache: make_client(fpl, redis))

    async def check(gameweek: int = 15, *args: str) -> int:
        return await script.run_check(["--gw", str(gameweek), *args])

    return check


async def test_a_right_restoration_is_equal_after_one_request(
    recorded_lineup: None, run: Run, fpl: FakeFpl, capsys: pytest.CaptureFixture[str]
) -> None:
    fpl.queue = [ok(SUBSTITUTED)]
    assert await run() == 0
    assert fpl.paths == [PATH]
    assert fpl.requests[0].headers["User-Agent"] == USER_AGENT
    output = capsys.readouterr().out
    assert "undone" in output
    assert "15 of 15 slots equal" in output


async def test_a_wrong_stored_row_is_reported_without_names_or_ids(
    recorded_lineup: None,
    run: Run,
    db: AsyncSession,
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 112 started in slot 5, and 346 came in for him from slot 13.
    for element, slot in ((112, 13), (346, 5)):
        await db.exec(
            update(GameweekPick)
            .where(col(GameweekPick.element_id) == element)
            .values(position=slot)
        )
    await db.commit()
    fpl.queue = [ok(SUBSTITUTED)]
    assert await run() == 1
    output = capsys.readouterr().out
    assert output.splitlines()[2:] == [
        "13 of 15 slots equal",
        "slot 5: stored player A, restored player B",
        "slot 5: multiplier stored 0, restored 1",
        "slot 13: stored player B, restored player A",
        "slot 13: multiplier stored 1, restored 0",
    ]


async def test_substitutions_the_rule_cannot_undo_are_a_failure_of_the_rule(
    recorded_lineup: None, run: Run, fpl: FakeFpl, capsys: pytest.CaptureFixture[str]
) -> None:
    subs = SUBSTITUTED["automatic_subs"]
    fpl.queue = [ok({**SUBSTITUTED, "automatic_subs": [subs[0], subs[0]]})]
    assert await run() == 1
    assert "automatic substitutions do not match the picks" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.Response(404), "FPL answered 404"),
        (httpx.Response(403), "FPL answered 403"),
        (ok({}), "unexpected body from FPL"),
    ],
    ids=["404", "403", "another body"],
)
async def test_an_fpl_that_does_not_answer_cannot_be_checked(
    recorded_lineup: None,
    run: Run,
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
    answer: httpx.Response,
    reason: str,
) -> None:
    fpl.queue = [answer]
    assert await run() == 2
    error = capsys.readouterr().err
    assert error.startswith("cannot check: ")
    assert reason in error
    assert "entry/" not in error  # the address holds the entry id


async def test_what_cannot_be_checked_is_not_asked_for(
    recorded_lineup: None,
    run: Run,
    db: AsyncSession,
    fpl: FakeFpl,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def refused(gameweek: int = 15) -> str:
        assert await run(gameweek) == 2
        assert fpl.requests == []
        return capsys.readouterr().err

    assert "gameweek 16 has not finished" in await refused(16)
    assert "gameweek 40 is not stored" in await refused(40)
    assert "no entry refresh stored your squad in gameweek 14" in await refused(14)

    # Stored after the first match: FPL may have substituted already.
    late = datetime(2026, 12, 12, 15, 1, tzinfo=UTC)
    await db.exec(update(IngestionRun).values(finished_at=late))
    await db.commit()
    assert "stored after the first kick-off" in await refused()
    await db.exec(update(IngestionRun).values(finished_at=STORED_AT))
    await db.exec(update(Fixture).values(gameweek=None))
    await db.commit()
    assert "no kick-off" in await refused()

    await db.exec(delete(GameweekPick).where(col(GameweekPick.position) == 15))
    await db.commit()
    assert "14 of 15 picks are stored" in await refused()


async def test_without_a_manager_or_a_database(
    run: Run, capsys: pytest.CaptureFixture[str], closed_port: int
) -> None:
    assert await run() == 2
    assert "no manager is marked as you" in capsys.readouterr().err
    nowhere = f"postgresql+psycopg://nobody@127.0.0.1:{closed_port}/deltaxi"
    assert await run(15, "--database-url", nowhere) == 2
    assert "the database cannot be read" in capsys.readouterr().err


async def test_the_database_itself_refuses_a_write(
    recorded_lineup: None, database_url: str
) -> None:
    engine = open_read_only(database_url)
    async with open_session(engine) as session:
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await session.exec(text("DELETE FROM gameweekpick"))  # type: ignore[call-overload]
    await engine.dispose()


def test_the_recordings_are_of_one_squad() -> None:
    assert EntryPicksResponse.model_validate(SUBSTITUTED) == SENT
