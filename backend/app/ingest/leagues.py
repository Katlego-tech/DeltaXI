"""The manager's classic leagues, and which of them can be analysed."""

import logging
from datetime import datetime

from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import upsert
from app.fpl_client import ClassicLeagueRef, EntryResponse
from app.models import LeagueEligibility, MiniLeague

logger = logging.getLogger(__name__)

PUBLIC, PRIVATE = "s", "x"


def eligibility_of(league: ClassicLeagueRef, size_cap: int) -> LeagueEligibility:
    """Decided from the entry alone, before any standings request."""
    if league.league_type == PUBLIC:
        return LeagueEligibility.skipped_public
    if league.rank_count > size_cap:
        return LeagueEligibility.skipped_size
    return LeagueEligibility.eligible


async def store_leagues(
    session: AsyncSession, entry: EntryResponse, *, size_cap: int, now: datetime
) -> None:
    """Upsert every classic league of the entry, skipped ones included. The caller commits."""
    leagues = entry.leagues.classic
    for league_type in sorted({league.league_type for league in leagues} - {PUBLIC, PRIVATE}):
        logger.warning("unknown league_type %r", league_type)
    rows = [
        MiniLeague(
            id=league.id,
            name=league.name,
            league_type=league.league_type,
            size=league.rank_count,
            eligibility=eligibility_of(league, size_cap),
            discovered_at=now,
        )
        for league in leagues
    ]
    await upsert(session, rows, keep={"discovered_at"})
