"""The commands: `uv run python -m app refresh-reference`, `refresh-entry` or `ingest-leagues`."""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from redis.asyncio import Redis
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import TtlCache
from app.config import Settings
from app.db import create_engine, open_session
from app.errors import DATABASE_UNREACHABLE
from app.fpl_client import FplClient, FplError
from app.ingest import GameweekNotLive, RunInProgress
from app.ingest.entry import refresh_entry
from app.ingest.leagues import discover_leagues, ingest_leagues, skip_reason_of
from app.ingest.reference import current_event, refresh_reference
from app.ingest.runs import utc_now
from app.models import IngestionRun, Manager, RunKind, RunStatus


class CannotRun(Exception):
    """The command has no way to start. The message says what is missing."""


async def run_command(argv: Sequence[str] | None = None) -> int:
    """Run one command and return its exit code: 0 only when all its runs are complete."""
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
        "--force", action="store_true", help="fetch the picks of a finished gameweek all the same"
    )
    arguments = parser.parse_args(argv)

    settings = Settings()
    engine = create_engine(settings.database_url)
    try:
        async with Redis.from_url(settings.redis_url) as redis, open_session(engine) as session:
            runs = await _run(arguments, settings, redis, session)
    except RunInProgress as error:
        print(f"{error}. If nothing else is running, that process was killed.", file=sys.stderr)
        return 1
    except (CannotRun, FplError, GameweekNotLive) as error:
        print(error, file=sys.stderr)
        return 1
    except DATABASE_UNREACHABLE as error:
        # The driver's own message: SQLAlchemy's adds the statement and the values it was writing.
        print(f"the database cannot be reached: {error.orig}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()

    for run in runs:
        _print_run(run)
    return 0 if all(run.status == RunStatus.complete for run in runs) else 1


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
) -> list[IngestionRun]:
    cache = TtlCache(redis)
    async with FplClient(cache) as client:
        if arguments.command == "refresh-reference":
            return [
                await refresh_reference(session, client, cache, force=arguments.force, now=utc_now)
            ]
        entry_id, size_cap = settings.entry_id, settings.league_size_cap
        if entry_id is None:
            raise CannotRun("set DELTAXI_ENTRY_ID to your FPL entry id")
        if arguments.command == "refresh-entry":
            return [await refresh_entry(session, client, entry_id, size_cap=size_cap, now=utc_now)]

        me = await session.exec(select(Manager.id).where(Manager.is_me))
        if me.first() != entry_id:
            raise CannotRun("your squad is not stored: run refresh-entry first")
        gameweek = arguments.gw
        if gameweek is None:
            gameweek = current_event((await client.get_bootstrap()).events, utc_now())
        if gameweek is None:
            raise GameweekNotLive(None)
        leagues = await discover_leagues(
            session, client, entry_id, size_cap=size_cap, now=utc_now()
        )
        await session.commit()
        if arguments.league is not None:
            leagues = [league for league in leagues if league.id == arguments.league]
            if not leagues:
                raise CannotRun(f"league {arguments.league} is not one of your leagues")
        for league in leagues:
            if reason := skip_reason_of(league, size_cap):
                print(f"league {league.id}: {reason}")
        return await ingest_leagues(
            session,
            client,
            redis,
            leagues,
            gameweek,
            size_cap=size_cap,
            force=arguments.force,
            now=utc_now,
        )


if __name__ == "__main__":
    sys.exit(asyncio.run(run_command()))
