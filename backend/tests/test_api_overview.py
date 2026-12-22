"""GET /api/v1/leagues/{id}/overview and the metrics snapshot behind it, on the invented league."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import running
from league_example import (
    GAMEWEEK,
    LEAGUE_ID,
    REFUSED_REDIS,
    RUN_FINISHED,
    NoFplCalls,
    add_league_run,
    add_mini_league,
    add_picks,
    add_standings,
    assert_envelope,
    assert_error,
    assert_json_types,
    get,
    p95_ms,
    store_example,
    store_full_size_league,
)
from redis.asyncio import Redis
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session, col
from sqlmodel.ext.asyncio.session import AsyncSession
from test_health import silent_server
from test_metrics import LEAGUE, ME, example_picks

from app.api.leagues import LeagueOverviewResponse
from app.main import create_app
from app.metrics import LeagueMetrics, league_metrics
from app.models import GameweekPick, LeagueEligibility, RunStatus
from app.snapshots import read_snapshot, rebuild_league_snapshots

OVERVIEW = f"/leagues/{LEAGUE_ID}/overview"
KEY = f"metrics:{LEAGUE_ID}:{GAMEWEEK}"
EXAMPLE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures/api/league-overview.json").read_text()
)
FIFTH_ENTRY = {"manager_id": 105, "rank": 5, "total": 600}


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest.fixture
async def reader(
    session: Session, database_url: str, environment: pytest.MonkeyPatch
) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url)
    async with AsyncSession(engine) as reader:
        yield reader
    await engine.dispose()


async def rebuild(
    reader: AsyncSession, redis: Redis, managers: list[int], computed_at: datetime = RUN_FINISHED
) -> None:
    await rebuild_league_snapshots(
        reader,
        redis,
        league_id=LEAGUE_ID,
        gameweek=GAMEWEEK,
        manager_ids_stored=managers,
        computed_at=computed_at,
    )


def direct_metrics(computed_at: datetime = RUN_FINISHED) -> LeagueMetrics:
    return league_metrics(
        LEAGUE_ID, GAMEWEEK, example_picks(), ME, LEAGUE["expected_entry_ids"], computed_at
    )


# --- The response ---


def test_design_example_round_trips() -> None:
    response = LeagueOverviewResponse.model_validate(EXAMPLE)
    assert response.model_dump(mode="json") == EXAMPLE
    assert_json_types(response, EXAMPLE)


async def test_the_snapshot_is_served_as_the_design_example(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_example(session)
    await rebuild(reader, redis, [102, 103, 104])

    response = await get(OVERVIEW)

    assert response.status_code == 200
    assert response.json() == EXAMPLE
    assert_envelope(response.json())


async def test_without_a_snapshot_the_metrics_come_from_the_picks(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_example(session)
    before = datetime.now(UTC).replace(microsecond=0)

    body = (await get(f"{OVERVIEW}?gw={GAMEWEEK}")).json()

    assert before <= datetime.fromisoformat(body["computed_at"]) <= datetime.now(UTC)
    assert body | {"computed_at": EXAMPLE["computed_at"]} == EXAMPLE
    assert await redis.exists(KEY) == 0  # a GET stores nothing


async def test_redis_refusing_connections_is_like_a_missing_snapshot(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session)
    environment.setenv("DELTAXI_REDIS_URL", REFUSED_REDIS)
    assert (await get(OVERVIEW)).json()["assets"] == EXAMPLE["assets"]


async def test_redis_that_never_answers_is_like_a_missing_snapshot(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session)
    async with silent_server() as port:
        environment.setenv("DELTAXI_REDIS_URL", f"redis://127.0.0.1:{port}/0")
        assert (await get(OVERVIEW)).json()["assets"] == EXAMPLE["assets"]


async def test_an_unreadable_snapshot_is_like_a_missing_one(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_example(session)
    await redis.set(KEY, '{"league_id": 900}')
    assert (await get(OVERVIEW)).json()["assets"] == EXAMPLE["assets"]


async def test_the_snapshot_order_is_passed_through(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_example(session)
    metrics = direct_metrics()
    shuffled = metrics.model_copy(
        update={
            "assets": metrics.assets[7:] + metrics.assets[:7],
            "rank_threat": metrics.rank_threat[::-1],
        }
    )
    await redis.set(KEY, shuffled.model_dump_json())

    body = (await get(OVERVIEW)).json()

    assert body["assets"] == EXAMPLE["assets"][7:] + EXAMPLE["assets"][:7]
    assert body["rank_threat"] == EXAMPLE["rank_threat"][::-1]


async def test_a_missing_entry_is_reported_as_partial(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_example(session, standings=[*LEAGUE["standings"], FIFTH_ENTRY])
    await rebuild(reader, redis, [102])

    body = (await get(OVERVIEW)).json()

    assert_envelope(body)
    counts = {"n_entries": 4, "expected_entries": 5, "missing_entry_ids": [105]}
    assert body == EXAMPLE | counts | {
        "status": "partial",
        "partial": {"leagues": [{"league_id": LEAGUE_ID, **counts, "missing_count": 1}]},
    }


async def test_no_request_reaches_fpl(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session)
    app = create_app()
    app.state.fpl_client = NoFplCalls()
    async with running(app) as client:
        assert (await client.get(f"/api/v1{OVERVIEW}")).status_code == 200


async def test_p95_from_the_snapshot_is_under_200_ms(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_full_size_league(session)
    await rebuild(reader, redis, [ME])
    assert await redis.exists(KEY) == 1

    p95 = await p95_ms(OVERVIEW)

    print(f"overview p95: {p95:.1f} ms")
    assert p95 < 200


# --- Stale ---


async def test_upstream_down_is_stale_since_the_last_good_run(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, standings=[*LEAGUE["standings"], FIFTH_ENTRY])

    body = (await get(OVERVIEW, upstream_down=True)).json()

    age = body["stale"].pop("age_seconds")
    assert 0 <= (datetime.now(UTC) - RUN_FINISHED).total_seconds() - age < 5
    assert body["stale"] == {
        "reason": "upstream_down",
        "since": "2026-11-29T19:51:10Z",
        "last_error": None,
    }
    assert body["status"] == "stale"
    assert body["partial"]["leagues"][0]["missing_count"] == 1


@pytest.mark.parametrize("good", [RunStatus.complete, RunStatus.partial])
async def test_a_failed_refresh_is_stale(
    environment: pytest.MonkeyPatch, session: Session, good: RunStatus
) -> None:
    store_example(session)
    good_at = RUN_FINISHED + timedelta(hours=1)
    add_league_run(session, good, good_at)
    add_league_run(session, RunStatus.failed, good_at + timedelta(hours=1), error="FPL is down")

    body = (await get(OVERVIEW)).json()

    assert body["status"] == "stale"
    assert body["stale"]["reason"] == "refresh_failed"
    assert body["stale"]["since"] == "2026-11-29T20:51:10Z"
    assert body["stale"]["last_error"] == "FPL is down"


async def test_a_failure_that_was_retried_or_belongs_elsewhere_is_not_stale(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session)
    add_league_run(session, RunStatus.failed, RUN_FINISHED - timedelta(hours=1))
    later = RUN_FINISHED + timedelta(hours=1)
    add_league_run(session, RunStatus.failed, later, league_id=901)
    add_league_run(session, RunStatus.failed, later, gameweek=GAMEWEEK - 1)
    assert (await get(OVERVIEW)).json()["status"] == "complete"


# --- Errors ---


async def test_nothing_ingested_is_404_and_never_zeros(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session)
    response = await get(f"{OVERVIEW}?gw=13")
    message = assert_error(response, 404, "no_league_data", league_id=LEAGUE_ID, gameweek=13)
    assert message == "no data for league 900 gameweek 13"


@pytest.mark.parametrize("league_id", [901, 2**31, 10**30])
async def test_unknown_league(environment: pytest.MonkeyPatch, league_id: int) -> None:
    response = await get(f"/leagues/{league_id}/overview")
    assert_error(response, 404, "league_not_found", league_id=league_id)


@pytest.mark.parametrize(
    ("eligibility", "size", "skip_reason"),
    [
        (LeagueEligibility.skipped_public, 250000, "skipped — public league"),
        (LeagueEligibility.skipped_size, 215, "skipped — 215 entries exceeds the cap of 100"),
    ],
)
async def test_skipped_league(
    environment: pytest.MonkeyPatch,
    session: Session,
    eligibility: LeagueEligibility,
    size: int,
    skip_reason: str,
) -> None:
    add_mini_league(session, 902, size=size, eligibility=eligibility)
    assert_error(
        await get("/leagues/902/overview"),
        404,
        "league_skipped",
        league_id=902,
        eligibility=eligibility.value,
        size=size,
        size_cap=100,
        skip_reason=skip_reason,
    )


async def test_my_picks_are_missing(environment: pytest.MonkeyPatch, session: Session) -> None:
    store_example(session, without_picks=[ME])
    response = await get(OVERVIEW)
    assert_error(
        response,
        404,
        "my_picks_missing",
        league_id=LEAGUE_ID,
        gameweek=GAMEWEEK,
        manager_id=ME,
    )


async def test_i_am_not_in_the_standings_yet(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    store_example(session, standings=[r for r in LEAGUE["standings"] if r["manager_id"] != ME])
    message = assert_error(
        await get(OVERVIEW),
        404,
        "my_picks_missing",
        league_id=LEAGUE_ID,
        gameweek=GAMEWEEK,
        manager_id=ME,
    )
    assert message == (
        "your standing or your picks are not stored for league 900 gameweek 12, "
        "so nothing can be compared with your squad"
    )


@pytest.mark.parametrize("endpoint", ["overview", "differentials"])
@pytest.mark.parametrize(
    ("league", "query", "param", "location"),
    [
        ("900", "?gw=0", "gw", "query"),
        ("900", "?gw=39", "gw", "query"),
        ("900", "?gw=abc", "gw", "query"),
        ("-1", "", "id", "path"),
        ("abc", "", "id", "path"),
    ],
)
async def test_invalid_parameters(
    environment: pytest.MonkeyPatch,
    endpoint: str,
    league: str,
    query: str,
    param: str,
    location: str,
) -> None:
    response = await get(f"/leagues/{league}/{endpoint}{query}")
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert [(e["param"], e["location"]) for e in error["details"]["errors"]] == [(param, location)]


# --- The snapshot ---


@pytest.mark.parametrize("microsecond", [0, 123456])
async def test_the_snapshot_equals_the_direct_computation(
    session: Session, reader: AsyncSession, redis: Redis, microsecond: int
) -> None:
    store_example(session)
    computed_at = RUN_FINISHED.replace(microsecond=microsecond)

    await rebuild(reader, redis, [], computed_at)  # no new picks, but this league's run ended

    assert await read_snapshot(redis, LEAGUE_ID, GAMEWEEK) == direct_metrics(computed_at)
    assert await redis.ttl(KEY) == -1  # it never expires


async def test_every_eligible_league_of_a_stored_manager_is_rebuilt(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_example(session)
    shared = [row for row in LEAGUE["standings"] if row["manager_id"] in (ME, 104)]
    for league_id, eligibility, members in (
        (901, LeagueEligibility.eligible, shared),
        (902, LeagueEligibility.skipped_size, shared),
        (903, LeagueEligibility.eligible, shared[:1]),
    ):
        add_mini_league(session, league_id, eligibility=eligibility)
        add_standings(session, members, league_id=league_id)

    await rebuild(reader, redis, [104])

    assert sorted(await redis.keys("metrics:*")) == [KEY.encode(), b"metrics:901:12"]


async def test_a_league_without_usable_picks_gets_no_snapshot(
    session: Session, reader: AsyncSession, redis: Redis
) -> None:
    store_example(session, without_picks=[ME, 102, 103, 104])
    await rebuild(reader, redis, [])
    add_picks(session, {"102": LEAGUE["picks"]["102"]})
    await rebuild(reader, redis, [102])
    assert await redis.keys("metrics:*") == []


async def test_one_corrupt_league_does_not_stop_the_others_and_loses_its_snapshot(
    session: Session, reader: AsyncSession, redis: Redis, caplog: pytest.LogCaptureFixture
) -> None:
    store_example(session)
    members = [row for row in LEAGUE["standings"] if row["manager_id"] in (ME, 102)]
    add_mini_league(session, 899)
    add_standings(session, members, league_id=899)
    await rebuild(reader, redis, [102])
    # A squad of 14: league 900 has it, league 899 does not.
    session.execute(
        delete(GameweekPick).where(
            col(GameweekPick.manager_id) == 103, col(GameweekPick.position) == 15
        )
    )
    session.commit()
    later = RUN_FINISHED + timedelta(hours=1)
    await rebuild(reader, redis, [102], later)
    assert await redis.keys("metrics:*") == [b"metrics:899:12"]
    snapshot = await read_snapshot(redis, 899, GAMEWEEK)
    assert snapshot is not None and snapshot.computed_at == later
    assert "league 900" in caplog.text


async def test_a_failed_write_removes_the_old_snapshot(
    session: Session, reader: AsyncSession, redis: Redis, caplog: pytest.LogCaptureFixture
) -> None:
    class RefusesWrites(Redis):
        async def set(self, *args: Any, **kwargs: Any) -> Any:
            raise ConnectionError("write refused")

    store_example(session)
    await rebuild(reader, redis, [])
    refuses_writes = RefusesWrites(connection_pool=redis.connection_pool)

    await rebuild(reader, refuses_writes, [])

    assert await redis.exists(KEY) == 0
    assert f"cannot write {KEY}" in caplog.text
    assert f"removed the outdated {KEY}" in caplog.text


async def test_a_redis_failure_does_not_stop_the_rebuild(
    session: Session, reader: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    store_example(session)
    refused = Redis.from_url(REFUSED_REDIS)
    await rebuild(reader, refused, [102])
    await refused.aclose()
    assert f"cannot write {KEY}" in caplog.text
    assert f"cannot remove {KEY}" in caplog.text
