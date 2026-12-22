"""The FastAPI application."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.api import health, leagues, me, players, report, strategies
from app.cache import TtlCache
from app.config import Settings
from app.db import create_engine
from app.errors import ApiJSONResponse, install_error_handling
from app.fpl_client import FplClient
from app.ingest.runs import utc_now
from app.scheduler import Scheduler, running_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    app.state.engine = create_engine(settings.database_url)
    app.state.redis = Redis.from_url(settings.redis_url)
    cache = TtlCache(app.state.redis)
    async with AsyncExitStack() as running:
        app.state.fpl_client = await running.enter_async_context(FplClient(cache))
        if settings.scheduler_enabled:
            scheduler = Scheduler(
                settings,
                app.state.engine,
                app.state.redis,
                cache,
                app.state.fpl_client,
                now=utc_now,
            )
            await running.enter_async_context(running_scheduler(scheduler))
        yield
    await app.state.redis.aclose()
    await app.state.engine.dispose()


def _configure_logging() -> None:
    """Write the app's own lines from INFO up. Uvicorn sets up only its own loggers."""
    logger = logging.getLogger("app")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)


async def _revalidate_always(request: Request, call_next: RequestResponseEndpoint) -> Response:
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"
    return response


def create_app() -> FastAPI:
    _configure_logging()
    settings = Settings()
    app = FastAPI(
        title="DeltaXI",
        lifespan=lifespan,
        default_response_class=ApiJSONResponse,
        # The API is JSON only and its contract is written by hand, so no generated docs.
        openapi_url=None,
        # A redirect would be a non-2xx response without the error body.
        redirect_slashes=False,
    )
    app.state.settings = settings
    app.state.fpl_client = None

    install_error_handling(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.cors_origin],
        allow_methods=["GET"],
        allow_headers=["Content-Type"],
        expose_headers=["Retry-After"],
        allow_credentials=False,
    )
    app.add_middleware(BaseHTTPMiddleware, dispatch=_revalidate_always)

    app.include_router(health.router, prefix="/api/v1")
    app.include_router(leagues.router, prefix="/api/v1")
    app.include_router(me.router, prefix="/api/v1")
    app.include_router(players.router, prefix="/api/v1")
    app.include_router(report.router, prefix="/api/v1")
    app.include_router(strategies.router, prefix="/api/v1")
    return app


app = create_app()
