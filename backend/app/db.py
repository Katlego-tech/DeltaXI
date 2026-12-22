"""The database engine and its sessions."""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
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
