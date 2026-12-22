"""G and the next deadline, read from stored gameweeks."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession
from test_health import add_gameweek

from app.gameweeks import current_gameweek, next_deadline, squad_from_gameweek
from app.models import ChipName, ChipPlay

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


# --- The squad after a Free Hit ---


def plays(name: ChipName, *gameweeks: int) -> list[ChipPlay]:
    return [ChipPlay(manager_id=1, name=name, gameweek=gw, played_at=FIRST) for gw in gameweeks]


@pytest.mark.parametrize(
    ("free_hits", "started_event", "g", "expected"),
    [
        pytest.param([], 1, 16, 16, id="none"),
        pytest.param([16], 1, 16, 15, id="last gameweek"),
        pytest.param([5], 1, 16, 16, id="an old one"),
        pytest.param([15, 16], 1, 16, 14, id="two in a row"),
        pytest.param([19, 20], 1, 20, 18, id="one in each half of the season"),
        pytest.param([16], 16, 16, None, id="in the first gameweek"),
        pytest.param([], 1, 0, None, id="before the season"),
        pytest.param([17], 1, 16, 16, id="a later one"),
    ],
)
def test_the_squad_held_is_that_of_the_last_gameweek_without_a_free_hit(
    free_hits: list[int], started_event: int, g: int, expected: int | None
) -> None:
    assert squad_from_gameweek(plays(ChipName.freehit, *free_hits), started_event, g) == expected


def test_no_other_chip_gives_a_squad_back() -> None:
    others = [name for name in ChipName if name != ChipName.freehit]
    assert squad_from_gameweek([p for name in others for p in plays(name, 16)], 1, 16) == 16
