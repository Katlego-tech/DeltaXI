"""Which gameweek it is, from the stored deadlines. The one place the API computes G."""

from datetime import datetime

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import Gameweek


async def current_gameweek(session: AsyncSession, now: datetime) -> int:
    """G: the highest gameweek whose deadline is at or before `now`; 0 before the first one."""
    passed = select(Gameweek.id).where(Gameweek.deadline_time <= now)
    return (await session.exec(passed.order_by(col(Gameweek.id).desc()).limit(1))).first() or 0


async def next_deadline(session: AsyncSession, now: datetime) -> datetime | None:
    """The first deadline after `now`, or None when the last one has passed."""
    ahead = select(Gameweek.deadline_time).where(Gameweek.deadline_time > now)
    return (await session.exec(ahead.order_by(col(Gameweek.deadline_time)).limit(1))).first()
