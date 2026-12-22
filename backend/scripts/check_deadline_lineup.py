"""Check the rule that undoes FPL's automatic substitutions, on my own squad of a real gameweek.

    uv run python scripts/check_deadline_lineup.py --gw 17 [--database-url ...]

The entry refresh of just after the deadline stored my lineup as it was set. Once the gameweek has
finished, FPL shows it with the substitutions made. This asks FPL for it again, undoes them as
`app.ingest.lineup` does, and compares the result with what is stored, slot by slot.

It sends one request to FPL (the client repeats it only if FPL fails to answer), and PostgreSQL
keeps its connection read-only. The output has no name and no id, so it can be published.
Exits 0 if the lineups are equal, 1 if they differ or the substitutions cannot be undone, and 2 if
there is nothing to compare.
"""

import argparse
import asyncio
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # when run as a script

from app.cache import TtlCache
from app.config import Settings
from app.db import create_engine, open_session
from app.fpl_client import FplClient, FplError, Pick
from app.ingest.lineup import SLOTS, deadline_lineup
from app.ingest.runs import RunFailed
from app.ingest.squads import read_positions
from app.models import (
    Fixture,
    Gameweek,
    GameweekPick,
    IngestionRun,
    Manager,
    RunKind,
    RunStatus,
)

COMPARED = ("multiplier", "is_captain", "is_vice_captain")

type Differences = dict[int, list[str]]  # by slot


class CannotCheck(Exception):
    """There is nothing to compare. The message has no name and no id."""


@dataclass(frozen=True)
class Recorded:
    """My lineup as the entry refresh stored it, before any match of the gameweek."""

    entry_id: int
    picks: list[Pick]
    stored_at: datetime


@dataclass(frozen=True)
class Checked:
    differences: Differences
    substitutions: int  # that FPL had made
    restored: bool  # whether undoing them changed anything
    stored_at: datetime
    requests: int


def compare(stored: Collection[Pick], restored: Collection[Pick]) -> Differences:
    """What differs in each slot. Players are letters, in the order in which they come up."""
    before = {pick.position: pick for pick in stored}
    after = {pick.position: pick for pick in restored}
    letters: dict[int, str] = {}

    def letter(element: int) -> str:
        return letters.setdefault(element, chr(ord("A") + len(letters)))

    differences: Differences = {}
    for slot in SLOTS:
        left, right = before[slot], after[slot]
        lines = []
        if left.element != right.element:
            lines.append(
                f"stored player {letter(left.element)}, restored player {letter(right.element)}"
            )
        lines += [
            f"{name} stored {getattr(left, name)}, restored {getattr(right, name)}"
            for name in COMPARED
            if getattr(left, name) != getattr(right, name)
        ]
        if lines:
            differences[slot] = lines
    return differences


def describe(gameweek: int, checked: Checked) -> str:
    stored_at = checked.stored_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    requests = f"{checked.requests} request{'' if checked.requests == 1 else 's'}"
    if checked.substitutions:
        plural = "" if checked.substitutions == 1 else "s"
        found = (
            f"FPL had made {checked.substitutions} automatic substitution{plural}, "
            f"which {'was' if checked.substitutions == 1 else 'were'} undone."
        )
    elif checked.restored:
        found = (
            "FPL had made no substitutions, but had moved the captain's multiplier, "
            "which was put back."
        )
    else:
        found = (
            "FPL had made no substitutions; nothing was restored. "
            "This proves nothing about the rule: run it again for another gameweek."
        )
    return "\n".join(
        [
            f"Gameweek {gameweek}: stored {stored_at}, compared with FPL's answer of now "
            f"({requests}).",
            found,
            f"{len(SLOTS) - len(checked.differences)} of {len(SLOTS)} slots equal",
            *(
                f"slot {slot}: {line}"
                for slot, lines in checked.differences.items()
                for line in lines
            ),
        ]
    )


def open_read_only(database_url: str) -> AsyncEngine:
    """An engine on whose connections PostgreSQL refuses every write."""
    engine = create_engine(database_url)

    @event.listens_for(engine.sync_engine, "do_connect")
    def refuse_writes(dialect: Any, record: Any, args: Any, options: dict[str, Any]) -> None:
        options["options"] += " -c default_transaction_read_only=on"

    return engine


async def read_recorded(session: AsyncSession, gameweek: int) -> Recorded:
    """What to compare with. Raises `CannotCheck` unless it is surely the lineup of the deadline."""
    entry_id = (await session.exec(select(Manager.id).where(Manager.is_me))).first()
    if entry_id is None:
        raise CannotCheck("no manager is marked as you: run refresh-entry first")
    stored = await session.get(Gameweek, gameweek)
    if stored is None:
        raise CannotCheck(f"gameweek {gameweek} is not stored")
    if not stored.finished:
        raise CannotCheck(
            f"gameweek {gameweek} has not finished, as far as is stored: "
            "wait for it, or run refresh-reference if it has"
        )

    # A later run of the gameweek does not fetch its picks again.
    first_run = select(func.min(IngestionRun.finished_at)).where(
        IngestionRun.kind == RunKind.entry,
        IngestionRun.target_id == entry_id,
        IngestionRun.gameweek == gameweek,
        IngestionRun.status == RunStatus.complete,
    )
    stored_at = (await session.exec(first_run)).one()
    if stored_at is None:
        raise CannotCheck(f"no entry refresh stored your squad in gameweek {gameweek}")
    rows = await session.exec(
        select(GameweekPick).where(
            GameweekPick.manager_id == entry_id, GameweekPick.gameweek == gameweek
        )
    )
    picks = [
        Pick(
            element=row.element_id,
            position=row.position,
            multiplier=row.multiplier,
            is_captain=row.is_captain,
            is_vice_captain=row.is_vice_captain,
        )
        for row in rows
    ]
    if sorted(pick.position for pick in picks) != SLOTS:
        raise CannotCheck(f"what is stored of gameweek {gameweek} is not 15 players in 15 slots")

    # Later, FPL may have substituted already, and the refresh has undone it with this same rule:
    # the rule would be compared with itself.
    first_match = select(func.min(Fixture.kickoff_time)).where(col(Fixture.gameweek) == gameweek)
    kickoff = (await session.exec(first_match)).one()
    if kickoff is None:
        raise CannotCheck(f"no kick-off of gameweek {gameweek} is stored")
    if stored_at >= kickoff:
        raise CannotCheck(
            f"the squad of gameweek {gameweek} was stored after the first kick-off, so it may "
            "not be a recording of the deadline"
        )
    return Recorded(entry_id, picks, stored_at)


async def check(session: AsyncSession, client: FplClient, gameweek: int) -> Checked:
    """Raises `CannotCheck`, and `RunFailed` when the rule cannot undo what FPL sent."""
    recorded = await read_recorded(session, gameweek)
    try:
        sent = await client.get_entry_picks(recorded.entry_id, gameweek)
    except FplError as error:
        # The address in the message holds the entry id.
        raise CannotCheck(str(error).removesuffix(f": {error.url}")) from None
    try:
        positions = await read_positions(session, sent)
    except RunFailed:  # its message lists the players
        raise CannotCheck(
            "FPL sent a player who is not stored: run refresh-reference first"
        ) from None
    lineup = deadline_lineup(sent, positions)
    return Checked(
        differences=compare(recorded.picks, lineup),
        substitutions=len(sent.automatic_subs),
        restored=lineup != sent.picks,
        stored_at=recorded.stored_at,
        requests=client.requests_sent,
    )


async def run_check(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare my lineup stored at a deadline with the one restored from FPL now."
    )
    parser.add_argument("--gw", type=int, required=True, help="a gameweek that has finished")
    parser.add_argument("--database-url", help="default: DELTAXI_DATABASE_URL")
    arguments = parser.parse_args(argv)
    settings = Settings()
    engine = open_read_only(arguments.database_url or settings.database_url)
    try:
        # The client wants a cache, but the picks are never cached: Redis is not contacted.
        async with (
            Redis.from_url(settings.redis_url) as redis,
            FplClient(TtlCache(redis)) as client,
            open_session(engine) as session,
        ):
            checked = await check(session, client, arguments.gw)
    except CannotCheck as error:
        print(f"cannot check: {error}", file=sys.stderr)
        return 2
    except SQLAlchemyError as error:
        # Its text would quote the statement and the values in it.
        reason = f"the database cannot be read ({type(error).__name__})"
        print(f"cannot check: {reason}", file=sys.stderr)
        return 2
    except RunFailed as error:
        print(f"the deadline lineup cannot be restored from FPL's answer: {error}")
        return 1
    finally:
        await engine.dispose()
    print(describe(arguments.gw, checked))
    return 1 if checked.differences else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run_check()))
