"""GET /api/v1/health against real PostgreSQL and Redis, up, down and hanging."""

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from conftest import running, silent_server
from sqlmodel import Session
from testcontainers.community.postgres import PostgresContainer

from app.api.health import HealthResponse
from app.cache import TtlCache
from app.fpl_client import FplClient, FplNotFound, FplUnavailable
from app.freshness import read_upstream_down, status_of
from app.main import create_app
from app.models import Gameweek, IngestionRun, RunKind, RunStatus
from app.schemas import PartialInfo, StaleInfo

HEALTH = "/api/v1/health"
NEVER_RUN = {
    "last_success_at": None,
    "last_run_status": None,
    "last_run_at": None,
    "last_error": None,
}
EXAMPLE = Path(__file__).parent / "fixtures" / "api" / "health.json"


async def get_health(*, upstream_down: bool | None = None) -> httpx.Response:
    app = create_app()
    if upstream_down is not None:
        app.dependency_overrides[read_upstream_down] = lambda: upstream_down
    async with running(app) as client:
        return await client.get(HEALTH)


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def add_run(
    session: Session,
    kind: RunKind,
    status: RunStatus,
    started_at: datetime,
    *,
    error: str | None = None,
    target_id: int | None = None,
) -> datetime:
    """Store a run that took 30 s (or is still going) and return its finish time."""
    finished_at = started_at + timedelta(seconds=30)
    ended = status not in (RunStatus.pending, RunStatus.running)
    session.add(
        IngestionRun(
            kind=kind,
            target_id=target_id,
            status=status,
            started_at=started_at,
            finished_at=finished_at if ended else None,
            error=error,
        )
    )
    session.commit()
    return finished_at


def add_gameweek(session: Session, number: int, deadline: datetime) -> None:
    session.add(
        Gameweek(
            id=number,
            name=f"Gameweek {number}",
            deadline_time=deadline,
            is_previous=False,
            is_current=False,
            is_next=False,
            finished=False,
            data_checked=False,
            updated_at=deadline,
        )
    )
    session.commit()


async def test_everything_up(environment: pytest.MonkeyPatch) -> None:
    before = now()
    response = await get_health()
    body = response.json()

    assert response.status_code == 200
    generated_at = body.pop("generated_at")
    assert generated_at.endswith("Z")
    assert before <= datetime.fromisoformat(generated_at) <= now()
    assert body == {
        "gameweek": None,
        "status": "complete",
        "partial": None,
        "stale": None,
        "db": "ok",
        "redis": "ok",
        "claude": "missing",
        "upstream": "ok",
        "degraded": [],
        "refresh": {"reference": NEVER_RUN, "entry": NEVER_RUN, "league": NEVER_RUN},
    }


async def test_claude_key_is_reported_and_never_shown(environment: pytest.MonkeyPatch) -> None:
    environment.setenv("ANTHROPIC_API_KEY", "configured-for-this-test")
    response = await get_health()
    assert response.json()["claude"] == "configured"
    assert response.json()["status"] == "complete"
    assert "configured-for-this-test" not in response.text


async def test_empty_claude_key_is_missing(environment: pytest.MonkeyPatch) -> None:
    environment.setenv("ANTHROPIC_API_KEY", "")
    assert (await get_health()).json()["claude"] == "missing"


async def test_redis_down_is_degraded(environment: pytest.MonkeyPatch, closed_port: int) -> None:
    environment.setenv("DELTAXI_REDIS_URL", f"redis://127.0.0.1:{closed_port}/0")
    response = await get_health()
    body = response.json()
    assert response.status_code == 200
    assert (body["db"], body["redis"]) == ("ok", "down")
    assert body["degraded"] == ["redis"]
    assert body["status"] == "partial"
    assert body["partial"] is None
    assert body["refresh"] is not None


async def test_redis_that_never_answers_is_down(environment: pytest.MonkeyPatch) -> None:
    async with silent_server() as port:
        environment.setenv("DELTAXI_REDIS_URL", f"redis://127.0.0.1:{port}/0")
        started = time.monotonic()
        body = (await get_health()).json()
        elapsed = time.monotonic() - started
    assert body["redis"] == "down"
    assert 0.5 <= elapsed < 2


async def test_database_down_is_503_with_the_same_body(
    environment: pytest.MonkeyPatch, closed_port: int
) -> None:
    environment.setenv("DELTAXI_DATABASE_URL", f"postgresql+psycopg://127.0.0.1:{closed_port}/x")
    response = await get_health()
    body = response.json()
    assert response.status_code == 503
    assert set(body) == set(HealthResponse.model_fields)
    assert (body["db"], body["redis"]) == ("down", "ok")
    assert body["degraded"] == ["db"]
    assert body["status"] == "partial"
    assert body["gameweek"] is None
    assert body["refresh"] is None


async def test_database_that_never_answers_is_down(environment: pytest.MonkeyPatch) -> None:
    async with silent_server() as port:
        environment.setenv("DELTAXI_DATABASE_URL", f"postgresql+psycopg://127.0.0.1:{port}/x")
        started = time.monotonic()
        response = await get_health()
        elapsed = time.monotonic() - started
    assert response.status_code == 503
    assert response.json()["db"] == "down"
    assert elapsed < 5


async def test_database_that_freezes_under_an_open_connection_is_down(
    environment: pytest.MonkeyPatch, postgres: PostgresContainer
) -> None:
    async with running(create_app()) as client:
        assert (await client.get(HEALTH)).json()["db"] == "ok"  # leaves a connection in the pool
        postgres.get_wrapped_container().pause()
        try:
            started = time.monotonic()
            frozen = await client.get(HEALTH)
            elapsed = time.monotonic() - started
        finally:
            postgres.get_wrapped_container().unpause()
        assert frozen.status_code == 503
        assert frozen.json()["db"] == "down"
        assert elapsed < 5
        assert (await client.get(HEALTH)).json()["db"] == "ok"


async def test_both_down(environment: pytest.MonkeyPatch, closed_port: int) -> None:
    environment.setenv("DELTAXI_DATABASE_URL", f"postgresql+psycopg://127.0.0.1:{closed_port}/x")
    environment.setenv("DELTAXI_REDIS_URL", f"redis://127.0.0.1:{closed_port}/0")
    response = await get_health(upstream_down=True)
    body = response.json()
    assert response.status_code == 503
    assert body["degraded"] == ["db", "redis"]
    assert body["status"] == "partial"
    assert body["stale"] == {
        "reason": "upstream_down",
        "since": body["generated_at"],
        "age_seconds": 0,
        "last_error": None,
    }


async def test_refresh_reports_the_runs(environment: pytest.MonkeyPatch, session: Session) -> None:
    start = now() - timedelta(hours=5)
    hour = timedelta(hours=1)
    reference_ok = add_run(session, RunKind.reference, RunStatus.complete, start)
    reference_failed = add_run(
        session, RunKind.reference, RunStatus.failed, start + hour, error="FPL unavailable"
    )
    add_run(session, RunKind.entry, RunStatus.complete, start)
    entry_ok = add_run(session, RunKind.entry, RunStatus.complete, start + hour)
    add_run(session, RunKind.entry, RunStatus.running, start + 2 * hour)
    league_partial = add_run(session, RunKind.league, RunStatus.partial, start, target_id=9001)

    body = (await get_health()).json()
    assert body["refresh"] == {
        "reference": {
            "last_success_at": iso(reference_ok),
            "last_run_status": "failed",
            "last_run_at": iso(reference_failed),
            "last_error": "FPL unavailable",
        },
        "entry": {
            "last_success_at": iso(entry_ok),
            "last_run_status": "running",
            "last_run_at": iso(start + 2 * hour),
            "last_error": None,
        },
        "league": {
            "last_success_at": None,
            "last_run_status": "partial",
            "last_run_at": iso(league_partial),
            "last_error": None,
        },
    }
    # A failed run alone does not make health stale: only the upstream flag does.
    assert body["status"] == "complete"


@pytest.mark.parametrize(
    ("of_leagues", "of_heal"),
    [(RunStatus.complete, RunStatus.failed), (RunStatus.failed, RunStatus.complete)],
)
async def test_the_league_refresh_is_about_leagues_and_not_about_rivals_squads(
    environment: pytest.MonkeyPatch, session: Session, of_leagues: RunStatus, of_heal: RunStatus
) -> None:
    """A run for the squads that Free Hits gave back to rivals has no league as its target."""
    start = now() - timedelta(hours=5)
    error = "FPL unavailable" if of_leagues == RunStatus.failed else None
    ended = add_run(session, RunKind.league, of_leagues, start, error=error, target_id=9001)
    other = "no squad" if of_heal == RunStatus.failed else None
    add_run(session, RunKind.league, of_heal, start + timedelta(hours=1), error=other)
    assert (await get_health()).json()["refresh"]["league"] == {
        "last_success_at": iso(ended) if of_leagues == RunStatus.complete else None,
        "last_run_status": of_leagues,
        "last_run_at": iso(ended),
        "last_error": error,
    }


async def test_upstream_down_is_stale_since_the_oldest_last_success(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    start = now() - timedelta(hours=5)
    hour = timedelta(hours=1)
    oldest = add_run(session, RunKind.reference, RunStatus.complete, start)
    add_run(session, RunKind.entry, RunStatus.complete, start + hour)
    add_run(session, RunKind.entry, RunStatus.failed, start + 2 * hour, error="earlier failure")
    add_run(session, RunKind.reference, RunStatus.failed, start + 3 * hour, error="latest failure")

    response = await get_health(upstream_down=True)
    body = response.json()
    assert response.status_code == 200
    assert (body["upstream"], body["status"], body["degraded"]) == ("down", "stale", [])
    age = datetime.fromisoformat(body["generated_at"]) - oldest
    assert body["stale"] == {
        "reason": "upstream_down",
        "since": iso(oldest),
        "age_seconds": int(age.total_seconds()),
        "last_error": "latest failure",
    }


async def test_upstream_down_before_any_run(environment: pytest.MonkeyPatch) -> None:
    body = (await get_health(upstream_down=True)).json()
    assert body["stale"]["since"] == body["generated_at"]
    assert body["stale"]["age_seconds"] == 0
    assert body["stale"]["last_error"] is None


async def test_upstream_flag_is_read_from_the_client(environment: pytest.MonkeyPatch) -> None:
    answers = iter([503, 503, 503, 503, 404])
    transport = httpx.MockTransport(lambda request: httpx.Response(next(answers)))
    app = create_app()
    async with running(app) as client:
        assert isinstance(app.state.fpl_client, FplClient)
        assert (await client.get(HEALTH)).json()["upstream"] == "ok"

        # The same client with FPL replaced, so that nothing here reaches the network.
        cache = TtlCache(app.state.redis)
        async with FplClient(cache, transport=transport, sleep=AsyncMock()) as fpl:
            app.state.fpl_client = fpl
            with pytest.raises(FplUnavailable):
                await fpl.get_fixtures()
            body = (await client.get(HEALTH)).json()
            assert (body["upstream"], body["stale"]["reason"]) == ("down", "upstream_down")

            with pytest.raises(FplNotFound):
                await fpl.get_entry(0)
            assert (await client.get(HEALTH)).json()["upstream"] == "ok"


async def test_shutdown_closes_the_fpl_client(environment: pytest.MonkeyPatch) -> None:
    app = create_app()
    async with running(app):
        fpl: FplClient = app.state.fpl_client
    with pytest.raises(RuntimeError, match="closed"):
        await fpl.get_fixtures()


async def test_degraded_outranks_stale_but_keeps_the_stale_object(
    environment: pytest.MonkeyPatch, closed_port: int
) -> None:
    environment.setenv("DELTAXI_REDIS_URL", f"redis://127.0.0.1:{closed_port}/0")
    body = (await get_health(upstream_down=True)).json()
    assert body["status"] == "partial"
    assert body["stale"]["reason"] == "upstream_down"


async def test_gameweek_is_the_last_one_past_its_deadline(
    environment: pytest.MonkeyPatch, session: Session
) -> None:
    add_gameweek(session, 11, now() - timedelta(days=8))
    add_gameweek(session, 12, now() - timedelta(days=1))
    add_gameweek(session, 13, now() + timedelta(days=6))
    assert (await get_health()).json()["gameweek"] == 12


def test_design_example_round_trips() -> None:
    example: dict[str, Any] = json.loads(EXAMPLE.read_text())
    assert HealthResponse.model_validate(example).model_dump(mode="json") == example


def test_status_is_the_worst_that_applies() -> None:
    moment = datetime(2026, 11, 29, 19, 55, tzinfo=UTC)
    stale = StaleInfo(reason="upstream_down", since=moment, age_seconds=0, last_error=None)
    partial = PartialInfo(leagues=[])
    assert status_of(None, None) == "complete"
    assert status_of(None, partial) == "partial"
    assert status_of(stale, partial) == "stale"
