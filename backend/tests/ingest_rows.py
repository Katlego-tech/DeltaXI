"""What the ingestion tests use to compare stored rows with what FPL sent."""

from datetime import datetime

from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession


async def stored[Row: SQLModel](db: AsyncSession, table: type[Row]) -> list[Row]:
    """Every row, read again from the database."""
    again = {"populate_existing": True}
    return list((await db.exec(select(table), execution_options=again)).all())


def when(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)
