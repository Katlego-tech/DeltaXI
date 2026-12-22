"""The commands: `uv run python -m app refresh-reference`, `refresh-entry` or `ingest-leagues`.

Each also builds the report and the strategies from what is then stored, as the scheduler does.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import TtlCache
from app.config import Settings
from app.db import create_engine, open_session
from app.errors import DATABASE_UNREACHABLE
from app.fpl_client import FplClient, FplError
from app.freshness import INGESTED
from app.gameweeks import current_gameweek
from app.ingest import GameweekNotLive, RunInProgress, StandingsNotStored
from app.ingest.entry import refresh_entry
from app.ingest.leagues import (
    discover_leagues,
    ingest_leagues,
    read_standing_entries,
    require_live,
    skip_reason_of,
)
from app.ingest.reference import current_event, refresh_reference
from app.ingest.runs import utc_now
from app.models import IngestionRun, Manager, RunKind, RunStatus
from app.report.facts import LAST_GAMEWEEK, IncompleteData, NoSquadYet
from app.scheduler import build_facts
from app.strategies import Thresholds

type Outcome = tuple[list[IngestionRun], list[StandingsNotStored]]  # the runs, and refusals


class CannotRun(Exception):
    """The command has no way to start. The message says what is missing."""


async def run_command(argv: Sequence[str] | None = None) -> int:
    """Run one command and return its exit code.

    0 only when all its runs are complete and no stored data is missing for the report.
    """
    parser = argparse.ArgumentParser(prog="python -m app", description="DeltaXI commands.")
    commands = parser.add_subparsers(dest="command", required=True)
    reference = commands.add_parser(
        "refresh-reference", help="store players, teams, gameweeks and fixtures"
    )
    reference.add_argument("--force", action="store_true", help="ignore the 12 h cache")
    commands.add_parser("refresh-entry", help="store the squad of DELTAXI_ENTRY_ID")
    leagues = commands.add_parser(
        "ingest-leagues", help="store the squads of everyone in your private leagues"
    )
    leagues.add_argument("--league", type=int, help="only the league with this id")
    leagues.add_argument("--gw", type=int, help="a gameweek other than the current one")
    leagues.add_argument(
        "--force",
        action="store_true",
        help="also fetch squads that FPL has already substituted, and those of a finished "
        "gameweek, and undo FPL's automatic substitutions: the lineup set at the deadline is "
        "stored, never the one after the substitutions",
    )
    arguments = parser.parse_args(argv)

    settings = Settings()
    engine = create_engine(settings.database_url)
    try:
        async with Redis.from_url(settings.redis_url) as redis, open_session(engine) as session:
            runs, refused = await _run(arguments, settings, redis, session)
        for run in runs:
            _print_run(run)
        for refusal in refused:
            print(refusal, file=sys.stderr)
        # A partial league run has stored something new too.
        stored = any(run.status in INGESTED for run in runs)
        facts_missing = stored and not await _build_facts(settings, engine)
    except RunInProgress as error:
        print(f"{error}. If nothing else is running, that process was killed.", file=sys.stderr)
        return 1
    except (CannotRun, FplError, GameweekNotLive, StandingsNotStored) as error:
        print(error, file=sys.stderr)
        return 1
    except DATABASE_UNREACHABLE as error:
        # The driver's own message: SQLAlchemy's adds the statement and the values it was writing.
        print(f"the database cannot be reached: {error.orig}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()

    complete = all(run.status == RunStatus.complete for run in runs)
    return 0 if complete and not refused and not facts_missing else 1


async def _build_facts(settings: Settings, engine: AsyncEngine) -> bool:
    """Returns False when stored data is missing. Having no squad yet is not a failure."""
    me, now = settings.entry_id, utc_now()
    if me is None:
        print("no report: set DELTAXI_ENTRY_ID to your FPL entry id", file=sys.stderr)
        return True
    async with open_session(engine) as session:
        gameweek = await current_gameweek(session, now)
        if not 0 < gameweek < LAST_GAMEWEEK:  # there is no squad yet, or no next gameweek
            return True
        thresholds = Thresholds.from_settings(settings)
        try:
            await build_facts(session, me, gameweek, thresholds, now=now)
        except NoSquadYet as error:
            advice = f"no report for gameweek {gameweek + 1}: {error}, run refresh-entry"
            print(advice, file=sys.stderr)
        except IncompleteData as error:
            print(f"no report for gameweek {gameweek + 1}: {error}", file=sys.stderr)
            return False
    return True


def _print_run(run: IngestionRun) -> None:
    what = f"league {run.target_id}" if run.kind == RunKind.league else run.kind
    where = "before the season" if run.gameweek is None else f"for gameweek {run.gameweek}"
    print(f"{what} run {where}: {run.status}, {run.request_count} FPL requests")
    if run.status == RunStatus.partial:
        missing = len(run.failed_entry_ids)
        print(f"{what}: the picks of {missing} of its entries are missing", file=sys.stderr)
    elif run.status != RunStatus.complete:
        print(run.error, file=sys.stderr)


async def _run(
    arguments: argparse.Namespace, settings: Settings, redis: Redis, session: AsyncSession
) -> Outcome:
    cache = TtlCache(redis)
    async with FplClient(cache) as client:
        if arguments.command == "refresh-reference":
            run = await refresh_reference(
                session, client, cache, force=arguments.force, now=utc_now
            )
            return [run], []
        entry_id, size_cap = settings.entry_id, settings.league_size_cap
        if entry_id is None:
            raise CannotRun("set DELTAXI_ENTRY_ID to your FPL entry id")
        if arguments.command == "refresh-entry":
            run = await refresh_entry(session, client, entry_id, size_cap=size_cap, now=utc_now)
            return [run], []

        return await _run_leagues(arguments, session, client, redis, entry_id, size_cap)


async def _run_leagues(
    arguments: argparse.Namespace,
    session: AsyncSession,
    client: FplClient,
    redis: Redis,
    entry_id: int,
    size_cap: int,
) -> Outcome:
    me = await session.exec(select(Manager.id).where(Manager.is_me))
    if me.first() != entry_id:
        raise CannotRun("your squad is not stored: run refresh-entry first")
    # All that can be refused is refused here, before the leagues are asked for.
    events, now = (await client.get_bootstrap()).events, utc_now()
    current = current_event(events, now)
    if current is None:
        raise GameweekNotLive(None)
    gameweek: int = current if arguments.gw is None else arguments.gw
    require_live(events, gameweek, now)
    if gameweek < current and not await read_standing_entries(session, gameweek, arguments.league):
        raise StandingsNotStored(gameweek, arguments.league)
    leagues = await discover_leagues(session, client, entry_id, size_cap=size_cap, now=utc_now())
    await session.commit()
    if arguments.league is not None:
        leagues = [league for league in leagues if league.id == arguments.league]
        if not leagues:
            raise CannotRun(f"league {arguments.league} is not one of your leagues")
    for league in leagues:
        if reason := skip_reason_of(league, size_cap):
            print(f"league {league.id}: {reason}")
    done = await ingest_leagues(
        session,
        client,
        redis,
        leagues,
        gameweek,
        size_cap=size_cap,
        force=arguments.force,
        now=utc_now,
    )
    if arguments.force:
        print(f"{len(done.restored)} squads restored to their deadline lineup")
    return done.runs, done.refused


if __name__ == "__main__":
    sys.exit(asyncio.run(run_command()))
