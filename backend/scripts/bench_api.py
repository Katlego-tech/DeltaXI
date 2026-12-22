"""Prove the response-time budget: 95 of 100 requests for a dashboard read take under 200 ms.

    uv run python scripts/bench_api.py [--base-url http://127.0.0.1:8000] [--database-url ...]
                                       [--requests 200] [--warmup 20] [--json]

It only reads. Over HTTP it sends GETs that ask for no narrative, so none can start a model call.
With `--database-url` it also runs the same requests through this checkout's own handlers, on
connections that PostgreSQL keeps read-only, and explains every query they make.

The output names no league, manager or player and shows none of their ids, so it can be published.
Exits 1 if a route is over the budget or answered anything but 200, or if nothing can be measured.
"""

import argparse
import asyncio
import json
import logging
import math
import re
import sys
import time
from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import event, func, select, table
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # when run as a script

from app.config import Settings
from app.main import create_app

LIMIT_MS = 200.0
LARGE_TABLE_ROWS = 1000  # reading a smaller table whole is what PostgreSQL should do
TIMEOUT_SECONDS = 10.0
API = "/api/v1"
NO_GENERATION = {"narrative": "false"}
# Refused at once, so the league metrics are computed from the picks: the slowest path there is.
NO_REDIS = "redis://127.0.0.1:1/0"

type Json = dict[str, Any]


class BenchError(Exception):
    """Nothing can be measured. The message carries no value from a response body but its code."""


@dataclass(frozen=True)
class Route:
    name: str  # shared by every league and strategy
    label: str
    path: str
    params: Mapping[str, int] = field(default_factory=dict)

    @property
    def query(self) -> dict[str, int | str]:
        return {**self.params, **NO_GENERATION}


@dataclass(frozen=True)
class Discovery:
    routes: list[Route]
    size_cap: int


@dataclass(frozen=True)
class Timing:
    label: str
    min_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float
    statuses: dict[str, int]


@dataclass(frozen=True)
class Scan:
    """One table read by a plan. `rows` is the size of a table that is read whole."""

    table: str
    index: str | None
    rows: int | None = None


@dataclass(frozen=True)
class Query:
    sql: str
    routes: tuple[str, ...]
    scans: tuple[Scan, ...]

    @property
    def large_scans(self) -> tuple[Scan, ...]:
        return tuple(scan for scan in self.scans if (scan.rows or 0) > LARGE_TABLE_ROWS)


# --- Timing ---


def percentile(values: Collection[float], percent: int) -> float:
    """The nearest-rank percentile: the smallest value that `percent` % of them do not exceed."""
    return sorted(values)[math.ceil(len(values) * percent / 100) - 1]


def passed(timings: Collection[Timing]) -> bool:
    return bool(timings) and all(
        timing.p95_ms < LIMIT_MS and timing.statuses.keys() == {"200"} for timing in timings
    )


def open_client(base_url: str, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    # The environment's proxies are ignored: they would be measured too.
    return httpx.Client(
        base_url=base_url, transport=transport, timeout=TIMEOUT_SECONDS, trust_env=False
    )


def _get(client: httpx.Client, route: Route) -> httpx.Response:
    try:
        return client.get(route.path, params=route.query)
    except httpx.HTTPError as error:
        raise BenchError(f"{route.label}: no answer ({type(error).__name__})") from None


def measure(client: httpx.Client, route: Route, *, requests: int, warmup: int) -> Timing:
    """Time `requests` requests, one after another, each until its whole body has arrived."""
    for _ in range(warmup):
        _get(client, route)
    times: list[float] = []
    statuses: Counter[str] = Counter()
    for _ in range(requests):
        started = time.perf_counter()
        response = _get(client, route)
        times.append((time.perf_counter() - started) * 1000)
        statuses[str(response.status_code)] += 1
    return Timing(
        label=route.label,
        min_ms=min(times),
        p50_ms=percentile(times, 50),
        p95_ms=percentile(times, 95),
        max_ms=max(times),
        statuses=dict(statuses),
    )


# --- Which routes ---


def label_leagues(leagues: Collection[Json]) -> dict[int, str]:
    """A name that can be published for each analysed league, by its id. The largest comes first."""
    analysed = [league for league in leagues if league["analysed"]]
    analysed.sort(key=lambda league: (-league["expected_entries"], league["league_id"]))
    return {
        league["league_id"]: f"league {number} ({league['expected_entries']} entries)"
        for number, league in enumerate(analysed, start=1)
    }


def discover(client: httpx.Client) -> Discovery:
    """The routes to measure, with the ids the API itself gives."""
    me = Route("me", "me", f"{API}/me")
    leagues = Route("leagues", "leagues", f"{API}/leagues")
    strategies = Route("strategies", "strategies", f"{API}/strategies")
    my_picks = _read(client, me)["picks"]
    listed = _read(client, leagues)
    items = _read(client, strategies)["strategies"]
    names = label_leagues(listed["leagues"])

    routes = [Route("report", "report", f"{API}/report"), strategies]
    routes += [_strategy_route(item, names) for item in items]
    routes.append(leagues)
    for league in listed["leagues"]:
        if league["league_id"] in names:
            routes += _league_routes(client, league, names[league["league_id"]])
    player = f"{API}/players/{my_picks[0]['element_id']}"
    routes += [me, Route("player", "player in my squad", player)]
    return Discovery(routes, listed["size_cap"])


def _read(client: httpx.Client, route: Route) -> Json:
    response = _get(client, route)
    if response.status_code != 200:
        raise BenchError(f"{route.label} answered {_outcome(response)}")
    body: Json = response.json()
    return body


def _outcome(response: httpx.Response) -> str:
    """The status and error code. The error message is left out, as it may hold an id."""
    try:
        return f"{response.status_code} {response.json()['error']['code']}"
    except ValueError, KeyError, TypeError:
        return str(response.status_code)


def _strategy_route(item: Json, names: Mapping[int, str]) -> Route:
    strategy_id, league_id = item["strategy_id"], item["league_id"]
    label, path = f"strategy {strategy_id}", f"{API}/strategies/{strategy_id}"
    if league_id is None:
        return Route("strategy", label, path)
    if league_id not in names:
        raise BenchError("the leagues changed while they were being read: run it again")
    return Route("strategy", f"{label}, {names[league_id]}", path, {"league_id": league_id})


def _league_routes(client: httpx.Client, league: Json, name: str) -> Iterator[Route]:
    path = f"{API}/leagues/{league['league_id']}"
    # Without `gw` the API would take the new gameweek between its deadline and its ingestion.
    params = {"gw": league["ingested_gameweek"]}
    yield Route("overview", f"overview, {name}", f"{path}/overview", params)
    differentials = Route(
        "differentials", f"differentials, {name}", f"{path}/differentials", params
    )
    yield differentials
    compared = _get(client, differentials)
    if compared.status_code == 200:
        rival = f"{path}/entries/{compared.json()['rival_manager_id']}/squad"
        yield Route("rival squad", f"rival squad, {name}", rival, params)


# --- Query plans ---


def read_plan(plan: Sequence[Json]) -> list[Scan]:
    """Each table the plan of `EXPLAIN (FORMAT JSON)` reads and the index it is read by, once."""
    return list(dict.fromkeys(_scans(plan[0]["Plan"], None)))


def _scans(node: Json, outer_table: str | None) -> Iterator[Scan]:
    # A bitmap index scan has no table of its own: it belongs to the heap scan around it.
    name = node.get("Relation Name", outer_table)
    if "Index Name" in node:
        yield Scan(name or "?", node["Index Name"])
    elif node["Node Type"] == "Seq Scan":
        yield Scan(node["Relation Name"], None)
    for child in node.get("Plans", []):
        yield from _scans(child, name)


def shorten(sql: str) -> str:
    """The statement from its FROM on, with `?` for each value or list of values."""
    sql = " ".join(sql.split())
    sql = re.sub(r"%\(\w+\)s(::(TIMESTAMP WITH TIME ZONE|\w+))?", "?", sql)
    sql = re.sub(r"\?(, \?)+", "?", sql)
    return sql[max(sql.find("FROM "), 0) :]


async def explain_routes(
    database_url: str, routes: Collection[Route], *, size_cap: int
) -> list[Query]:
    """Every query this checkout's handlers make for `routes`, with how PostgreSQL would run it."""
    app = create_app()
    app.state.settings = Settings().model_copy(
        update={
            "database_url": database_url,
            "redis_url": NO_REDIS,
            "league_size_cap": size_cap,
            "scheduler_enabled": False,  # it would call FPL
            "anthropic_api_key": None,
        }
    )
    logging.disable()  # the app's own lines name leagues by id
    try:
        async with app.router.lifespan_context(app):
            engine: AsyncEngine = app.state.engine
            _make_read_only(engine)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://bench") as client:
                statements = await _capture(client, engine, routes)
            async with engine.connect() as connection:
                return await _explain(connection, statements)
    except SQLAlchemyError as error:
        # Its text would quote the statement and the values in it.
        raise BenchError(f"the database cannot be read ({type(error).__name__})") from None
    finally:
        logging.disable(logging.NOTSET)


def _make_read_only(engine: AsyncEngine) -> None:
    @event.listens_for(engine.sync_engine, "do_connect")
    def refuse_writes(dialect: Any, record: Any, args: Any, options: Json) -> None:
        options["options"] += " -c default_transaction_read_only=on"


type Statement = tuple[str, str, Any]  # route name, SQL as sent to the driver, parameters


async def _capture(
    client: httpx.AsyncClient, engine: AsyncEngine, routes: Collection[Route]
) -> list[Statement]:
    statements: list[Statement] = []
    for route in routes:

        def record(
            connection: Any, cursor: Any, sql: str, parameters: Any, *_: Any, name: str = route.name
        ) -> None:
            statements.append((name, sql, parameters))

        event.listen(engine.sync_engine, "before_cursor_execute", record)
        response = await client.get(route.path, params=route.query)
        event.remove(engine.sync_engine, "before_cursor_execute", record)
        if response.status_code != 200:
            raise BenchError(
                f"{route.label} answered {_outcome(response)} when run on the given database: "
                "is it the one behind that API, at the same version?"
            )
    return statements


async def _explain(connection: AsyncConnection, statements: list[Statement]) -> list[Query]:
    """One entry for each different query and plan."""
    sizes: dict[str, int] = {}
    routes: dict[tuple[str, tuple[Scan, ...]], dict[str, None]] = {}
    for name, sql, parameters in statements:
        explained = await connection.exec_driver_sql(f"EXPLAIN (FORMAT JSON) {sql}", parameters)
        scans = []
        for scan in read_plan(explained.scalar_one()):
            if scan.index is None and scan.table not in sizes:
                counted = await connection.execute(
                    select(func.count()).select_from(table(scan.table))
                )
                sizes[scan.table] = counted.scalar_one()
            rows = sizes[scan.table] if scan.index is None else None
            scans.append(Scan(scan.table, scan.index, rows))
        # The same tables joined in another order are not another way to read them.
        scans.sort(key=lambda scan: (scan.table, scan.index or ""))
        routes.setdefault((shorten(sql), tuple(scans)), {})[name] = None
    return [Query(sql, tuple(names), scans) for (sql, scans), names in routes.items()]


# --- Output ---


def _timing_lines(timings: Sequence[Timing]) -> Iterator[str]:
    width = max(len(timing.label) for timing in timings)
    yield f"{'route':<{width}}  {'min':>7}  {'p50':>7}  {'p95':>7}  {'max':>7}  statuses"
    for timing in timings:
        figures = (timing.min_ms, timing.p50_ms, timing.p95_ms, timing.max_ms)
        times = "  ".join(f"{figure:7.1f}" for figure in figures)
        statuses = ", ".join(f"{status} x{n}" for status, n in sorted(timing.statuses.items()))
        verdict = "" if passed([timing]) else "  <-- FAILED"
        yield f"{timing.label:<{width}}  {times}  {statuses}{verdict}"


def _query_lines(queries: Sequence[Query]) -> Iterator[str]:
    yield "Plans of the queries behind these routes, as this checkout runs them without Redis."
    yield f"A sequential scan is flagged when its table has over {LARGE_TABLE_ROWS} rows."
    yield "It can still be right there: when the query wants most of the table, or any one row."
    for query in queries:
        yield ""
        yield f"{', '.join(query.routes)}: {query.sql}"
        for scan in query.scans:
            if scan.index is not None:
                yield f"    {scan.index} on {scan.table}"
            else:
                flag = "  <-- LARGE TABLE" if scan in query.large_scans else ""
                yield f"    Seq Scan on {scan.table} ({scan.rows} rows){flag}"
        if not query.scans:
            yield "    reads no table"
    flagged = sum(bool(query.large_scans) for query in queries)
    yield ""
    yield f"{len(queries)} different queries, {flagged} with a sequential scan of a large table"


def _report(
    timings: Sequence[Timing], queries: Sequence[Query] | None, arguments: argparse.Namespace
) -> str:
    if arguments.json:
        body = {
            "requests": arguments.requests,
            "warmup": arguments.warmup,
            "limit_ms": LIMIT_MS,
            "large_table_rows": LARGE_TABLE_ROWS,
            "passed": passed(timings),
            "routes": [asdict(timing) for timing in timings],
            "queries": None if queries is None else [asdict(query) for query in queries],
        }
        return json.dumps(body, indent=2)
    lines = [
        f"{arguments.requests} requests to each route, one after another, after "
        f"{arguments.warmup} to warm up. Times in ms.",
        "",
        *_timing_lines(timings),
        "",
        f"p95 < {LIMIT_MS:.0f} ms and only 200s: {'PASSED' if passed(timings) else 'FAILED'}",
        "",
    ]
    if queries is None:
        lines.append("The queries were not explained: no --database-url was given.")
    else:
        lines += _query_lines(queries)
    return "\n".join(lines)


def _at_least(minimum: int) -> Any:
    def count(text: str) -> int:
        if (value := int(text)) < minimum:
            raise argparse.ArgumentTypeError(f"must be at least {minimum}")
        return value

    return count


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prove the response-time budget of the API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="the running API")
    parser.add_argument("--database-url", help="its database, to explain the queries too")
    parser.add_argument("--requests", type=_at_least(1), default=200, help="measured, per route")
    parser.add_argument("--warmup", type=_at_least(0), default=20, help="not measured, per route")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    arguments = parser.parse_args(argv)
    queries = None
    try:
        with open_client(arguments.base_url) as client:
            found = discover(client)
            timings = [
                measure(client, route, requests=arguments.requests, warmup=arguments.warmup)
                for route in found.routes
            ]
        if arguments.database_url:
            queries = asyncio.run(
                explain_routes(arguments.database_url, found.routes, size_cap=found.size_cap)
            )
    except BenchError as error:
        print(f"bench: {error}", file=sys.stderr)
        return 1
    print(_report(timings, queries, arguments))
    return 0 if passed(timings) else 1


if __name__ == "__main__":
    sys.exit(main())
