"""Players, teams, gameweeks, chip windows and fixtures: the data every report starts from."""

from collections.abc import Callable, Iterable
from datetime import datetime
from uuid import UUID

from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import TtlCache
from app.db import upsert
from app.fpl_client import (
    BOOTSTRAP_TTL_SECONDS,
    Event,
    FetchedBootstrap,
    FixtureRecord,
    FplClient,
)
from app.gameweeks import current_gameweek
from app.ingest.runs import RunFailed, create_run, execute_run, known_values, utc_now
from app.models import (
    ChipName,
    ChipWindow,
    Fixture,
    Gameweek,
    IngestionRun,
    Player,
    PlayerGameweekSnapshot,
    PlayerStatus,
    Position,
    RunKind,
    RunStatus,
    Team,
)

FIXTURES_FETCHED_KEY = "fpl:fixtures-fetched-at"


def current_event(events: Iterable[Event], now: datetime) -> int | None:
    """G: the highest event whose deadline is at or before `now`, or None before the first one."""
    return max((event.id for event in events if event.deadline_time <= now), default=None)


async def refresh_reference(
    session: AsyncSession,
    client: FplClient,
    cache: TtlCache,
    *,
    force: bool = False,
    now: Callable[[], datetime] = utc_now,
    created: set[UUID] | None = None,
) -> IngestionRun:
    """Store what FPL says about players, teams, gameweeks and fixtures, or nothing at all.

    The id of the run is added to `created`. `session` comes from `open_session` and has nothing
    pending. Raises `RunInProgress`.
    """
    has_fixtures = (await session.exec(select(Fixture.id).limit(1))).first() is not None
    run = await create_run(
        session,
        RunKind.reference,
        target_id=None,
        gameweek=await current_gameweek(session, now()) or None,
        now=now(),
        created=created,
    )
    fixtures_fetched_at: datetime | None = None

    async def work() -> None:
        nonlocal fixtures_fetched_at
        bootstrap = await client.get_bootstrap(force=force)
        fixtures: list[FixtureRecord] | None = None
        if force or not has_fixtures or not await _fixtures_are_fresh(cache, bootstrap):
            fixtures = await client.get_fixtures()
            fixtures_fetched_at = now()

        # The gameweeks stored before this run may be old, or none at all.
        run.gameweek = current_event(bootstrap.events, now())
        with known_values():
            groups = _bootstrap_rows(bootstrap)
        if fixtures is not None and fixtures_fetched_at is not None:
            groups.append(_fixture_rows(fixtures, fixtures_fetched_at))
        for rows in groups:
            await upsert(session, rows)

    await execute_run(session, client, run, work, now=now)
    # Only once the rows are stored: a failed run must not count as a fetch.
    if run.status == RunStatus.complete and fixtures_fetched_at is not None:
        fetched = fixtures_fetched_at.isoformat().encode()
        await cache.set(FIXTURES_FETCHED_KEY, fetched, ttl_seconds=BOOTSTRAP_TTL_SECONDS)
    return run


async def _fixtures_are_fresh(cache: TtlCache, bootstrap: FetchedBootstrap) -> bool:
    """Whether fixtures were stored in the last 12 h and since this bootstrap was fetched."""
    fetched = await cache.get(FIXTURES_FETCHED_KEY)
    return fetched is not None and datetime.fromisoformat(fetched.decode()) >= bootstrap.fetched_at


def _bootstrap_rows(bootstrap: FetchedBootstrap) -> list[list[SQLModel]]:
    """The rows of each table, in an order that satisfies the foreign keys.

    Raises `ValueError` for a position, status or chip that the model has no name for.
    """
    fetched_at = bootstrap.fetched_at
    # Snapshots describe the run-up to the first deadline after the fetch, not after this run: a
    # cached body may be older than a deadline that has passed. After the last, the last gameweek.
    ahead = [event.id for event in bootstrap.events if event.deadline_time > fetched_at]
    described = min(ahead) if ahead else current_event(bootstrap.events, fetched_at)
    if described is None:
        raise RunFailed("FPL sent no gameweeks")
    return [
        [
            Team(
                id=team.id,
                name=team.name,
                short_name=team.short_name,
                strength=team.strength,
                updated_at=fetched_at,
            )
            for team in bootstrap.teams
        ],
        [
            Gameweek(
                id=event.id,
                name=event.name,
                deadline_time=event.deadline_time,
                is_previous=event.is_previous,
                is_current=event.is_current,
                is_next=event.is_next,
                finished=event.finished,
                data_checked=event.data_checked,
                updated_at=fetched_at,
            )
            for event in bootstrap.events
        ],
        [
            ChipWindow(
                id=chip.id,
                name=ChipName(chip.name),
                number=chip.number,
                start_event=chip.start_event,
                stop_event=chip.stop_event,
            )
            for chip in bootstrap.chips
        ],
        [
            Player(
                id=element.id,
                web_name=element.web_name,
                first_name=element.first_name,
                second_name=element.second_name,
                team_id=element.team,
                position=Position(element.element_type),
                removed=element.removed,
                updated_at=fetched_at,
            )
            for element in bootstrap.elements
        ],
        [
            PlayerGameweekSnapshot(
                player_id=element.id,
                gameweek=described,
                now_cost=element.now_cost,
                cost_change_event=element.cost_change_event,
                cost_change_start=element.cost_change_start,
                form=element.form,
                selected_by_percent=element.selected_by_percent,
                ep_next=element.ep_next,
                points_per_game=element.points_per_game,
                total_points=element.total_points,
                minutes=element.minutes,
                status=PlayerStatus(element.status),
                chance_of_playing_next_round=element.chance_of_playing_next_round,
                news=element.news,
                news_added=element.news_added,
                transfers_in_event=element.transfers_in_event,
                transfers_out_event=element.transfers_out_event,
                captured_at=fetched_at,
            )
            for element in bootstrap.elements
        ],
    ]


def _fixture_rows(fixtures: list[FixtureRecord], fetched_at: datetime) -> list[SQLModel]:
    return [
        Fixture(
            id=fixture.id,
            gameweek=fixture.event,
            kickoff_time=fixture.kickoff_time,
            team_h_id=fixture.team_h,
            team_a_id=fixture.team_a,
            team_h_difficulty=fixture.team_h_difficulty,
            team_a_difficulty=fixture.team_a_difficulty,
            started=fixture.started,
            finished=fixture.finished,
            team_h_score=fixture.team_h_score,
            team_a_score=fixture.team_a_score,
            updated_at=fetched_at,
        )
        for fixture in fixtures
    ]
