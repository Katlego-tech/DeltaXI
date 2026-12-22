"""Every non-2xx response has the one error body, and every response the transport headers."""

import logging
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
from conftest import running
from fastapi import FastAPI, HTTPException, Path, Query
from sqlalchemy import text

from app.db import open_session
from app.errors import ApiError
from app.main import create_app

ORIGIN = "http://localhost:3000"


def add_failing_routes(app: FastAPI) -> None:
    @app.get("/test/items/{item_id}")
    async def item(
        item_id: Annotated[int, Path(ge=1)], gw: Annotated[int, Query(ge=1, le=38)] = 1
    ) -> dict[str, int]:
        return {"item_id": item_id, "gw": gw}

    @app.get("/test/api-error")
    async def api_error() -> None:
        raise ApiError("no_report", 404, "no report for gameweek 3", {"gameweek": 3})

    @app.get("/test/crash")
    async def crash() -> None:
        raise RuntimeError("secret detail in /srv/app.py")

    @app.get("/test/teapot")
    async def teapot() -> None:
        raise HTTPException(418, "outside the contract")

    @app.get("/test/database")
    async def database() -> None:
        async with open_session(app.state.engine) as session:
            await session.connection()

    @app.get("/test/bad-sql")
    async def bad_sql() -> None:
        async with open_session(app.state.engine) as session:
            connection = await session.connection()
            await connection.execute(text("SELECT * FROM missing_table"))


@pytest.fixture
async def client(environment: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    add_failing_routes(app)
    async with running(app) as client:
        yield client


def error(code: str, message: str, details: dict[str, object]) -> dict[str, object]:
    return {"error": {"code": code, "message": message, "details": details}}


@pytest.mark.parametrize("path", ["/nope", "/api/v1/health/", "/docs", "/openapi.json"])
async def test_unknown_route(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(path)
    assert response.status_code == 404
    assert response.json() == error("not_found", f"no such route: {path}", {"path": path})


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def test_other_methods(client: httpx.AsyncClient, method: str) -> None:
    response = await client.request(method, "/api/v1/health")
    assert response.status_code == 405
    assert response.headers["allow"] == "GET"
    assert response.json() == error(
        "method_not_allowed", f"{method} is not allowed, only GET", {"allowed": ["GET"]}
    )


@pytest.mark.parametrize("gw", ["0", "39", "abc"])
async def test_bad_query_parameter(client: httpx.AsyncClient, gw: str) -> None:
    response = await client.get("/test/items/1", params={"gw": gw})
    body = response.json()
    assert response.status_code == 422
    assert set(body) == {"error"}
    assert body["error"]["code"] == "validation_error"
    [problem] = body["error"]["details"]["errors"]
    assert (problem["param"], problem["location"]) == ("gw", "query")
    assert set(problem) == {"param", "location", "message"}


async def test_every_bad_parameter_is_listed(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/items/0", params={"gw": "39"})
    problems = response.json()["error"]["details"]["errors"]
    assert {(p["param"], p["location"]) for p in problems} == {("item_id", "path"), ("gw", "query")}


async def test_unknown_query_parameter_is_ignored(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/items/1", params={"other": "x"})
    assert response.status_code == 200


async def test_api_error(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/api-error")
    assert response.status_code == 404
    assert response.json() == error("no_report", "no report for gameweek 3", {"gameweek": 3})


@pytest.mark.parametrize("path", ["/test/crash", "/test/teapot", "/test/bad-sql"])
async def test_unhandled_exception_is_logged_not_returned(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture, path: str
) -> None:
    with caplog.at_level(logging.ERROR):
        response = await client.get(path, headers={"Origin": ORIGIN})
    assert response.status_code == 500
    assert response.json() == error("internal_error", "unexpected server error", {})
    assert [record.exc_info is not None for record in caplog.records] == [True]
    # Without this header the browser would hide the body from the frontend.
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["cache-control"] == "no-cache"


async def test_unreachable_database(environment: pytest.MonkeyPatch) -> None:
    environment.setenv("DELTAXI_DATABASE_URL", "postgresql+psycopg://127.0.0.1:1/x")
    app = create_app()
    add_failing_routes(app)
    async with running(app) as client:
        response = await client.get("/test/database")
    assert response.status_code == 503
    assert response.json() == error("db_unavailable", "the database cannot be reached", {})


@pytest.mark.parametrize(
    "path", ["/api/v1/health", "/nope", "/test/items/0", "/test/api-error", "/test/crash"]
)
async def test_transport_headers(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(path, headers={"Origin": ORIGIN})
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["access-control-expose-headers"] == "Retry-After"
    assert "access-control-allow-credentials" not in response.headers


async def test_cors_origin_comes_from_the_environment(environment: pytest.MonkeyPatch) -> None:
    environment.setenv("DELTAXI_CORS_ORIGIN", "http://dash.test")
    async with running(create_app()) as client:
        allowed = await client.get("/api/v1/health", headers={"Origin": "http://dash.test"})
        refused = await client.get("/api/v1/health", headers={"Origin": ORIGIN})
    assert allowed.headers["access-control-allow-origin"] == "http://dash.test"
    assert "access-control-allow-origin" not in refused.headers
