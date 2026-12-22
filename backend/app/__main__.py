"""The commands: `uv run python -m app refresh-reference` and `refresh-entry`."""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from redis.asyncio import Redis
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import TtlCache
from app.config import Settings
from app.db import create_engine, open_session
from app.errors import DATABASE_UNREACHABLE
from app.fpl_client import FplClient, FplError
from app.ingest import GameweekNotLive, RunInProgress
from app.ingest.entry import refresh_entry
from app.ingest.reference import refresh_reference
from app.ingest.runs import utc_now
from app.models import IngestionRun, RunStatus


class CannotRun(Exception):
    """The command has no way to start. The message says what is missing."""


async def run_command(argv: Sequence[str] | None = None) -> int:
    """Run one command and return its exit code: 0 only when its run is complete."""
    parser = argparse.ArgumentParser(prog="python -m app", description="DeltaXI commands.")
    commands = parser.add_subparsers(dest="command", required=True)
    reference = commands.add_parser(
        "refresh-reference", help="store players, teams, gameweeks and fixtures"
    )
    reference.add_argument("--force", action="store_true", help="ignore the 12 h cache")
    commands.add_parser("refresh-entry", help="store the squad of DELTAXI_ENTRY_ID")
    arguments = parser.parse_args(argv)

    settings = Settings()
    engine = create_engine(settings.database_url)
    try:
        async with Redis.from_url(settings.redis_url) as redis, open_session(engine) as session:
            run = await _run(arguments, settings, TtlCache(redis), session)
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

    where = "before the season" if run.gameweek is None else f"for gameweek {run.gameweek}"
    print(f"{run.kind} run {where}: {run.status}, {run.request_count} FPL requests")
    if run.status != RunStatus.complete:
        print(run.error, file=sys.stderr)
        return 1
    return 0


async def _run(
    arguments: argparse.Namespace, settings: Settings, cache: TtlCache, session: AsyncSession
) -> IngestionRun:
    async with FplClient(cache) as client:
        if arguments.command == "refresh-reference":
            return await refresh_reference(
                session, client, cache, force=arguments.force, now=utc_now
            )
        if settings.entry_id is None:
            raise CannotRun("set DELTAXI_ENTRY_ID to your FPL entry id")
        return await refresh_entry(
            session, client, settings.entry_id, size_cap=settings.league_size_cap, now=utc_now
        )


if __name__ == "__main__":
    sys.exit(asyncio.run(run_command()))
