"""G and the next deadline, read from stored gameweeks."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession
from test_health import add_gameweek

from app.gameweeks import current_gameweek, next_deadline

FIRST = datetime(2026, 8, 14, 17, 30, tzinfo=UTC)
SECOND = FIRST + timedelta(days=7)
ONE_SECOND = timedelta(seconds=1)


@pytest.fixture
async def reader(session: Session, database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url)
    async with AsyncSession(engine) as reader:
        yield reader
    await engine.dispose()


@pytest.mark.parametrize(
    ("moment", "gameweek", "deadline"),
    [
        (FIRST - ONE_SECOND, 0, FIRST),
        (FIRST, 1, SECOND),
        (SECOND - ONE_SECOND, 1, SECOND),
        (SECOND, 2, None),
    ],
)
async def test_around_the_deadlines(
    session: Session,
    reader: AsyncSession,
    moment: datetime,
    gameweek: int,
    deadline: datetime | None,
) -> None:
    add_gameweek(session, 1, FIRST)
    add_gameweek(session, 2, SECOND)
    assert await current_gameweek(reader, moment) == gameweek
    assert await next_deadline(reader, moment) == deadline


async def test_no_gameweeks_stored(reader: AsyncSession) -> None:
    assert await current_gameweek(reader, FIRST) == 0
    assert await next_deadline(reader, FIRST) is None
