"""Shared fixtures: real PostgreSQL and Redis, migrated by Alembic, emptied between tests."""

import asyncio
import os
import socket
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Self

import httpx
import pytest
from fake_fpl import FakeClock, FakeFpl, make_client
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import Engine, create_engine, text
from sqlmodel import Session, SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from app import __main__ as cli
from app import main
from app.cache import TtlCache
from app.db import create_engine as create_async_engine
from app.db import open_session
from app.fpl_client import FplClient

BACKEND = Path(__file__).resolve().parent.parent


def run_alembic(database_url: str, *args: str) -> None:
    """Run the real Alembic command line against `database_url`."""
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env={**os.environ, "DELTAXI_DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client for `app`, inside its start-up and shutdown."""
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://api.test") as client,
    ):
        yield client


@asynccontextmanager
async def silent_server() -> AsyncIterator[int]:
    """A server that accepts connections and never answers."""

    async def swallow(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()
        writer.close()

    server = await asyncio.start_server(swallow, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()


@pytest.fixture
def closed_port() -> Iterator[int]:
    """A port that refuses connections: bound here, so nothing else can take it, never listening."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        yield reserved.getsockname()[1]


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18.6", driver="psycopg") as postgres:
        yield postgres


@pytest.fixture(scope="session")
def database_url(postgres: PostgresContainer) -> str:
    url = postgres.get_connection_url()
    run_alembic(url, "upgrade", "head")
    return url


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    with RedisContainer("redis:8.10.2") as redis:
        yield f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"


@pytest.fixture(scope="session")
def shared_engine(database_url: str) -> Iterator[Engine]:
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def engine(shared_engine: Engine) -> Iterator[Engine]:
    """The migrated database, emptied after the test."""
    yield shared_engine
    tables = ", ".join(f'"{name}"' for name in SQLModel.metadata.tables)
    with shared_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


@pytest.fixture
def environment(
    monkeypatch: pytest.MonkeyPatch, engine: Engine, database_url: str, redis_url: str
) -> pytest.MonkeyPatch:
    """Environment variables for a healthy app without a Claude key. Tests override from here.

    The scheduler is off: a test that wants it turns it on.
    """
    for name in ("DELTAXI_ENTRY_ID", "DELTAXI_LEAGUE_SIZE_CAP", "DELTAXI_CORS_ORIGIN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("DELTAXI_DATABASE_URL", database_url)
    monkeypatch.setenv("DELTAXI_REDIS_URL", redis_url)
    monkeypatch.setenv("DELTAXI_SCHEDULER_ENABLED", "false")
    return monkeypatch


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def fpl(clock: FakeClock) -> FakeFpl:
    return FakeFpl(clock)


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    async with Redis.from_url(redis_url) as redis:
        await redis.flushdb()
        yield redis
        await redis.flushdb()


@pytest.fixture
async def client(fpl: FakeFpl, redis: Redis) -> AsyncIterator[FplClient]:
    async with make_client(fpl, redis) as client:
        yield client


@pytest.fixture
async def db(engine: Engine, database_url: str) -> AsyncIterator[AsyncSession]:
    """An async session of the app's own kind, on the emptied database."""
    async_engine = create_async_engine(database_url)
    async with open_session(async_engine) as session:
        yield session
    await async_engine.dispose()


@pytest.fixture
def command(
    environment: pytest.MonkeyPatch, redis: Redis, fpl: FakeFpl, clock: FakeClock
) -> Callable[..., Awaitable[int]]:
    """The command line for entry 1, with FPL and the clock replaced."""

    def client(cache: TtlCache) -> FplClient:
        return FplClient(
            cache,
            transport=httpx.MockTransport(fpl.handle),
            monotonic=clock.monotonic,
            sleep=clock.sleep,
            now=clock.utc_now,
        )

    environment.setattr(cli, "FplClient", client)
    environment.setattr(cli, "utc_now", clock.utc_now)
    environment.setenv("DELTAXI_ENTRY_ID", "1")
    return cli.run_command


class ScenarioTime(datetime):
    """`datetime` for the API modules, on the clock of the test."""

    clock: FakeClock

    @classmethod
    def now(cls, tz: Any = None) -> Self:
        return cls.fromisoformat(cls.clock.utc_now().isoformat())


@pytest.fixture
async def api(
    environment: pytest.MonkeyPatch, client: FplClient, clock: FakeClock
) -> AsyncIterator[httpx.AsyncClient]:
    """The app at the time of the test, sharing its FPL client."""
    environment.setattr(ScenarioTime, "clock", clock, raising=False)
    for module in ("health", "report", "strategies"):
        environment.setattr(f"app.api.{module}.datetime", ScenarioTime)
    app = main.create_app()
    async with running(app) as http:
        app.state.fpl_client = client
        yield http
