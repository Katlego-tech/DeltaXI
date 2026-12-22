"""GET /health: what is up, what is down, and when the data was last refreshed."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import open_session
from app.errors import DATABASE_UNREACHABLE
from app.freshness import (
    RunHistory,
    UpstreamDownDep,
    compute_stale,
    read_run_history,
    status_of,
)
from app.gameweeks import current_gameweek
from app.models import RunKind, RunStatus
from app.schemas import Envelope, UtcDateTime

logger = logging.getLogger(__name__)
router = APIRouter()

REDIS_TIMEOUT_SECONDS = 0.5
DATABASE_TIMEOUT_SECONDS = 3.0

UpOrDown = Literal["ok", "down"]


class RefreshInfo(BaseModel):
    last_success_at: UtcDateTime | None
    last_run_status: RunStatus | None
    last_run_at: UtcDateTime | None
    last_error: str | None


class Refresh(BaseModel):
    reference: RefreshInfo
    entry: RefreshInfo
    league: RefreshInfo


class HealthResponse(Envelope):
    generated_at: UtcDateTime
    db: UpOrDown
    redis: UpOrDown
    claude: Literal["configured", "missing"]
    upstream: UpOrDown
    degraded: list[Literal["db", "redis"]]
    refresh: Refresh | None


@dataclass(frozen=True)
class DatabaseState:
    gameweek: int
    histories: dict[RunKind, RunHistory]


async def read_database(engine: AsyncEngine, now: datetime) -> DatabaseState:
    async with open_session(engine) as session:
        await (await session.connection()).execute(text("SELECT 1"))
        return DatabaseState(
            gameweek=await current_gameweek(session, now),
            histories={kind: await read_run_history(session, kind) for kind in RunKind},
        )


async def check_database(engine: AsyncEngine, now: datetime) -> DatabaseState | None:
    """What health reports from the database, or None when it is down.

    `asyncio.timeout` would not do: cancelling a query on a frozen server waits for that server.
    So a read that takes too long is cancelled and left to clean up on its own.
    """
    read = asyncio.create_task(read_database(engine, now))
    done, _ = await asyncio.wait({read}, timeout=DATABASE_TIMEOUT_SECONDS)
    if not done:
        read.cancel()
        logger.warning("health: database down: no answer in %s s", DATABASE_TIMEOUT_SECONDS)
        return None
    try:
        return read.result()
    except DATABASE_UNREACHABLE as error:
        logger.warning("health: database down: %r", error)
        return None


async def redis_answers(redis: Redis) -> bool:
    try:
        async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
            await redis.ping()
    except (RedisError, OSError) as error:  # TimeoutError is an OSError
        logger.warning("health: redis down: %r", error)
        return False
    return True


def refresh_info(history: RunHistory) -> RefreshInfo:
    newest, last_complete = history.newest, history.last_complete
    return RefreshInfo(
        last_success_at=last_complete.finished_at if last_complete else None,
        last_run_status=newest.status if newest else None,
        last_run_at=(newest.finished_at or newest.started_at) if newest else None,
        last_error=newest.error if newest else None,
    )


@router.get("/health")
async def get_health(
    request: Request, response: Response, upstream_down: UpstreamDownDep
) -> HealthResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    database, redis_ok = await asyncio.gather(
        check_database(request.app.state.engine, now), redis_answers(request.app.state.redis)
    )
    degraded: list[Literal["db", "redis"]] = []
    if database is None:
        degraded.append("db")
        response.status_code = 503
    if not redis_ok:
        degraded.append("redis")

    histories = database.histories if database else {}
    stale = compute_stale(histories.values(), upstream_down=upstream_down, now=now)
    return HealthResponse(
        gameweek=(database.gameweek or None) if database else None,
        generated_at=now,
        # A dependency that is down outranks stale here. `partial` stays null: it is for leagues.
        status="partial" if degraded else status_of(stale, None),
        partial=None,
        stale=stale,
        db="ok" if database else "down",
        redis="ok" if redis_ok else "down",
        claude="configured" if request.app.state.settings.anthropic_api_key else "missing",
        upstream="down" if upstream_down else "ok",
        degraded=degraded,
        refresh=(
            Refresh(
                reference=refresh_info(histories[RunKind.reference]),
                entry=refresh_info(histories[RunKind.entry]),
                league=refresh_info(histories[RunKind.league]),
            )
            if database
            else None
        ),
    )
