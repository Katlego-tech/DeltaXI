"""The database engine and its sessions."""

from collections.abc import Collection, Sequence
from typing import cast

from sqlalchemy import Table, inspect
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

CONNECT_TIMEOUT_SECONDS = 2


def create_engine(database_url: str) -> AsyncEngine:
    """Connections open on first use, so this succeeds while the database is down."""
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS, "options": "-c timezone=UTC"},
    )


def open_session(engine: AsyncEngine) -> AsyncSession:
    """Use as `async with open_session(engine) as session`."""
    return AsyncSession(engine, expire_on_commit=False)


async def upsert(
    session: AsyncSession, rows: Sequence[SQLModel], *, keep: Collection[str] = ()
) -> None:
    """Insert rows of one table, overwriting those with the same primary key. The caller commits.

    The columns in `keep` are written once and never overwritten.
    Objects the session has already loaded are not refreshed.
    """
    if not rows:
        return
    table = cast(Table, inspect(type(rows[0])).local_table)
    statement = insert(table)
    key = [column.name for column in table.primary_key]
    changes = {
        column.name: statement.excluded[column.name]
        for column in table.columns
        if column.name not in key and column.name not in keep
    }
    connection = await session.connection()
    await connection.execute(
        statement.on_conflict_do_update(index_elements=key, set_=changes),
        [row.model_dump() for row in rows],
    )
