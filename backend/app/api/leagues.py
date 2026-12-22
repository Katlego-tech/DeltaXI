"""GET /leagues: every league of mine. GET /leagues/{id}/...: what a private league owns."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import distinct_on
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.squad_run import read_squad_run
from app.db import open_session
from app.errors import ApiError
from app.freshness import (
    UpstreamDownDep,
    compute_stale,
    partial_info,
    read_ingested_gameweeks,
    read_league_history,
    status_of,
)
from app.gameweeks import current_gameweek
from app.ingest.leagues import skip_reason_of
from app.metrics import (
    DifferentialRow,
    LeagueAssetMetric,
    LeagueEntryRow,
    MissingPicksError,
    NoPicksError,
    leader_comparison,
    pick_comparison_target,
)
from app.models import (
    ChipName,
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    ManagerGameweek,
    MiniLeague,
    Player,
    RunKind,
    RunStatus,
    Team,
)
from app.report.facts import SQUAD_SIZE
from app.schemas import (
    Envelope,
    LeagueRef,
    PartialInfo,
    PartialLeague,
    PositionName,
    UtcDateTime,
)
from app.snapshots import compute_metrics, read_my_id, read_picks, read_snapshot

router = APIRouter()

MAX_STORED_ID = 2**31 - 1  # a larger id fits no database column, so no league has it

LEAGUE_ORDER = [
    LeagueEligibility.eligible,
    LeagueEligibility.skipped_size,
    LeagueEligibility.skipped_public,
]

LeagueId = Annotated[int, Path(alias="id", ge=1)]
RequestedGameweek = Annotated[int | None, Query(alias="gw", ge=1, le=38)]


class PlayerLabel(BaseModel):
    """The player fields joined onto every row, so a screen needs no second lookup."""

    web_name: str
    team_short_name: str
    position: PositionName


class LeagueAssetOut(LeagueAssetMetric, PlayerLabel):
    in_my_squad: bool
    my_squad_slot: int | None


class LeagueOverviewResponse(Envelope):
    computed_at: UtcDateTime
    league: LeagueRef
    n_entries: int
    expected_entries: int
    missing_entry_ids: list[int]
    assets: list[LeagueAssetOut]
    rank_threat: list[LeagueAssetOut]


class LeagueRun(BaseModel):
    run_id: UUID
    status: RunStatus
    gameweek: int | None
    started_at: UtcDateTime
    finished_at: UtcDateTime | None
    failed_entry_ids: list[int]
    error: str | None


class LeagueItem(LeagueRef):
    league_type: str
    ingested_gameweek: int | None  # may be an earlier one than the response's
    metrics_status: Literal["complete", "partial"] | None
    n_entries: int | None
    expected_entries: int | None
    my_rank: int | None
    my_total: int | None
    last_run: LeagueRun | None  # of any status and gameweek


class LeaguesResponse(Envelope):
    generated_at: UtcDateTime
    size_cap: int
    leagues: list[LeagueItem]


class DifferentialRowOut(DifferentialRow, PlayerLabel):
    pass


class EntryRef(BaseModel):
    manager_id: int
    entry_name: str
    player_name: str
    rank: int
    total: int


class DifferentialsResponse(Envelope):
    computed_at: UtcDateTime
    standings_as_of: UtcDateTime
    league: LeagueRef
    rival_manager_id: int
    compared_against: Literal["leader", "second"]
    rival: EntryRef
    me: EntryRef
    rows: list[DifferentialRowOut]


def league_ref(league: MiniLeague, size_cap: int, *, analysed: bool) -> LeagueRef:
    return LeagueRef(
        league_id=league.id,
        name=league.name,
        eligibility=league.eligibility,
        size=league.size,
        size_cap=size_cap,
        skip_reason=skip_reason_of(league, size_cap),
        analysed=analysed,
    )


def in_listed_order(leagues: Iterable[MiniLeague]) -> list[MiniLeague]:
    return sorted(leagues, key=lambda league: (LEAGUE_ORDER.index(league.eligibility), league.id))


async def _read_analysed_league(session: AsyncSession, league_id: int, size_cap: int) -> LeagueRef:
    """The league, or the error that says why it has no metrics."""
    league = await session.get(MiniLeague, league_id) if league_id <= MAX_STORED_ID else None
    if league is None:
        message = f"league {league_id} is not one of yours"
        raise ApiError("league_not_found", 404, message, {"league_id": league_id})
    skip_reason = skip_reason_of(league, size_cap)
    if skip_reason is not None:
        details = {
            "league_id": league_id,
            "eligibility": league.eligibility.value,
            "size": league.size,
            "size_cap": size_cap,
            "skip_reason": skip_reason,
        }
        message = f"league {league_id} is not analysed: {skip_reason}"
        raise ApiError("league_skipped", 404, message, details)
    return league_ref(league, size_cap, analysed=True)


def _no_league_data(league_id: int, gameweek: int) -> ApiError:
    return ApiError(
        "no_league_data",
        404,
        f"no data for league {league_id} gameweek {gameweek}",
        {"league_id": league_id, "gameweek": gameweek},
    )


def _my_picks_missing(league_id: int, gameweek: int, me: int) -> ApiError:
    return ApiError(
        "my_picks_missing",
        404,
        f"your standing or your picks are not stored for league {league_id} gameweek {gameweek}, "
        "so nothing can be compared with your squad",
        {"league_id": league_id, "gameweek": gameweek, "manager_id": me},
    )


async def _read_labels(session: AsyncSession, element_ids: Iterable[int]) -> dict[int, PlayerLabel]:
    rows = await session.exec(
        select(Player, Team.short_name)
        .join(Team, col(Team.id) == Player.team_id)
        .where(col(Player.id).in_(element_ids))
    )
    return {
        player.id: PlayerLabel(
            web_name=player.web_name, team_short_name=short_name, position=player.position
        )
        for player, short_name in rows
    }


async def _read_my_slots(session: AsyncSession, gameweek: int) -> dict[int, int]:
    """My squad slot for each element I picked."""
    me = await read_my_id(session)
    rows = await session.exec(
        select(GameweekPick.element_id, GameweekPick.position).where(
            GameweekPick.manager_id == me, GameweekPick.gameweek == gameweek
        )
    )
    return dict(rows.all())


@dataclass(frozen=True)
class _Standing:
    """What is stored of one league for one gameweek."""

    entries: dict[int, LeagueEntry]
    missing: list[int]  # those without picks

    @property
    def n_entries(self) -> int:
        return len(self.entries) - len(self.missing)


async def _read_standings(session: AsyncSession, gameweek: int) -> dict[int, _Standing]:
    rows = (await session.exec(select(LeagueEntry).where(LeagueEntry.gameweek == gameweek))).all()
    with_picks = set(
        await session.exec(
            select(GameweekPick.manager_id).where(GameweekPick.gameweek == gameweek).distinct()
        )
    )
    entries: dict[int, dict[int, LeagueEntry]] = defaultdict(dict)
    for row in rows:
        entries[row.league_id][row.manager_id] = row
    return {
        league_id: _Standing(members, sorted(members.keys() - with_picks))
        for league_id, members in entries.items()
    }


async def _read_newest_runs(session: AsyncSession) -> dict[int | None, IngestionRun]:
    """The newest run of each league, whatever its status and gameweek."""
    league_id = col(IngestionRun.target_id)
    newest = (
        select(IngestionRun)
        .ext(distinct_on(league_id))
        .where(IngestionRun.kind == RunKind.league)
        .order_by(league_id, col(IngestionRun.started_at).desc())
    )
    return {run.target_id: run for run in await session.exec(newest)}


@router.get("/leagues")
async def get_leagues(request: Request, upstream_down: UpstreamDownDep) -> LeaguesResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    size_cap: int = request.app.state.settings.league_size_cap
    async with open_session(request.app.state.engine) as session:
        squad = await read_squad_run(session, now, upstream_down=upstream_down)
        leagues = (await session.exec(select(MiniLeague))).all()
        ingested = await read_ingested_gameweeks(session, up_to=squad.gameweek)
        runs = await _read_newest_runs(session)
        standings = await _read_standings(session, squad.gameweek)

    nothing_stored = _Standing({}, [])
    items: list[LeagueItem] = []
    partial: list[PartialLeague] = []
    for league in in_listed_order(leagues):
        eligible = league.eligibility == LeagueEligibility.eligible
        gameweek = ingested.get(league.id) if eligible else None
        analysed = gameweek == squad.gameweek
        standing = standings.get(league.id, nothing_stored)
        mine = standing.entries.get(squad.me.id) if analysed else None
        if analysed and standing.missing:
            partial.append(
                PartialLeague(
                    league_id=league.id,
                    n_entries=standing.n_entries,
                    expected_entries=len(standing.entries),
                    missing_entry_ids=standing.missing,
                    missing_count=len(standing.missing),
                )
            )
        # The status and counts are those of the league's metrics, by their own definition.
        status: Literal["complete", "partial"] = "partial" if standing.missing else "complete"
        items.append(
            LeagueItem(
                **dict(league_ref(league, size_cap, analysed=analysed)),
                league_type=league.league_type,
                ingested_gameweek=gameweek,
                metrics_status=status if analysed else None,
                n_entries=standing.n_entries if analysed else None,
                expected_entries=len(standing.entries) if analysed else None,
                my_rank=mine.rank if mine else None,
                my_total=mine.total if mine else None,
                last_run=_league_run(runs.get(league.id)) if eligible else None,
            )
        )
    partial_leagues = PartialInfo(leagues=partial) if partial else None
    return LeaguesResponse(
        gameweek=squad.gameweek,
        generated_at=squad.finished_at,
        status=status_of(squad.stale, partial_leagues),
        partial=partial_leagues,
        stale=squad.stale,
        size_cap=size_cap,
        leagues=items,
    )


def _league_run(run: IngestionRun | None) -> LeagueRun | None:
    if run is None:
        return None
    return LeagueRun(
        run_id=run.id,
        status=run.status,
        gameweek=run.gameweek,
        started_at=run.started_at,
        finished_at=run.finished_at,
        failed_entry_ids=run.failed_entry_ids,
        error=run.error,
    )


@router.get("/leagues/{id}/overview")
async def get_overview(
    request: Request,
    upstream_down: UpstreamDownDep,
    league_id: LeagueId,
    gw: RequestedGameweek = None,
) -> LeagueOverviewResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    state = request.app.state
    async with open_session(state.engine) as session:
        league = await _read_analysed_league(session, league_id, state.settings.league_size_cap)
        gameweek = gw or await current_gameweek(session, now)
        metrics = await read_snapshot(state.redis, league_id, gameweek)
        if metrics is None:
            try:
                metrics = await compute_metrics(session, league_id, gameweek, now)
            except NoPicksError as error:
                raise _no_league_data(league_id, gameweek) from error
            except MissingPicksError as error:
                raise _my_picks_missing(league_id, gameweek, error.manager_id) from error
        history = await read_league_history(session, league_id, gameweek)
        labels = await _read_labels(session, [asset.element_id for asset in metrics.assets])
        my_slots = await _read_my_slots(session, gameweek)

    def with_labels(assets: Iterable[LeagueAssetMetric]) -> list[LeagueAssetOut]:
        return [
            LeagueAssetOut(
                **dict(asset),
                **dict(labels[asset.element_id]),
                in_my_squad=asset.element_id in my_slots,
                my_squad_slot=my_slots.get(asset.element_id),
            )
            for asset in assets
        ]

    stale = compute_stale([history], upstream_down=upstream_down, now=now, check_refresh=True)
    partial = partial_info([metrics])
    return LeagueOverviewResponse(
        gameweek=gameweek,
        computed_at=metrics.computed_at,
        status=status_of(stale, partial),
        partial=partial,
        stale=stale,
        league=league,
        n_entries=metrics.n_entries,
        expected_entries=metrics.expected_entries,
        missing_entry_ids=metrics.missing_entry_ids,
        assets=with_labels(metrics.assets),
        rank_threat=with_labels(metrics.rank_threat),
    )


async def _read_entries(
    session: AsyncSession, league_id: int, gameweek: int
) -> dict[int, EntryRef]:
    rows = await session.exec(
        select(Manager, LeagueEntry)
        .join(LeagueEntry, col(LeagueEntry.manager_id) == Manager.id)
        .where(LeagueEntry.league_id == league_id, LeagueEntry.gameweek == gameweek)
    )
    return {
        manager.id: EntryRef(
            manager_id=manager.id,
            entry_name=manager.entry_name,
            player_name=manager.player_name,
            rank=entry.rank,
            total=entry.total,
        )
        for manager, entry in rows
    }


async def _has_picks(session: AsyncSession, gameweek: int, manager_ids: Iterable[int]) -> bool:
    any_pick = (
        select(GameweekPick.manager_id)
        .where(GameweekPick.gameweek == gameweek, col(GameweekPick.manager_id).in_(manager_ids))
        .limit(1)
    )
    return (await session.exec(any_pick)).first() is not None


@router.get("/leagues/{id}/differentials")
async def get_differentials(
    request: Request,
    upstream_down: UpstreamDownDep,
    league_id: LeagueId,
    gw: RequestedGameweek = None,
) -> DifferentialsResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    state = request.app.state
    async with open_session(state.engine) as session:
        league = await _read_analysed_league(session, league_id, state.settings.league_size_cap)
        gameweek = gw or await current_gameweek(session, now)
        entries = await _read_entries(session, league_id, gameweek)
        history = await read_league_history(session, league_id, gameweek)
        run = history.last_complete or history.newest
        if run is None or not await _has_picks(session, gameweek, entries):
            raise _no_league_data(league_id, gameweek)

        me = await read_my_id(session)
        if me not in entries:
            raise _my_picks_missing(league_id, gameweek, me)
        if len(entries) == 1:
            raise ApiError(
                "no_comparison_target",
                409,
                f"you are the only entry in league {league_id}",
                {"league_id": league_id, "gameweek": gameweek},
            )
        standings = [
            LeagueEntryRow(manager_id=entry.manager_id, rank=entry.rank, total=entry.total)
            for entry in entries.values()
        ]
        rival, compared_against = pick_comparison_target(standings, me)
        picks = await read_picks(session, gameweek, [me, rival])
        try:
            comparison = leader_comparison(picks, standings, me)
        except MissingPicksError as error:
            if error.manager_id == me:
                raise _my_picks_missing(league_id, gameweek, me) from error
            place = "the league leader" if compared_against == "leader" else "second place"
            raise ApiError(
                "comparison_target_missing_picks",
                409,
                f"picks for entry {rival} ({place}) are not stored for gameweek {gameweek}, "
                "so no comparison can be made",
                {
                    "league_id": league_id,
                    "gameweek": gameweek,
                    "entry_id": rival,
                    "compared_against": compared_against,
                },
            ) from error
        labels = await _read_labels(session, [row.element_id for row in comparison.rows])

    stale = compute_stale([history], upstream_down=upstream_down, now=now, check_refresh=True)
    return DifferentialsResponse(
        gameweek=gameweek,
        computed_at=now,
        # While the first run is still going there is no finish time, so its start is used.
        standings_as_of=run.finished_at or run.started_at,
        status=status_of(stale, None),
        partial=None,  # only my squad and the rival's are read; a missing one is an error above
        stale=stale,
        league=league,
        rival_manager_id=comparison.rival_manager_id,
        compared_against=comparison.compared_against,
        rival=entries[comparison.rival_manager_id],
        me=entries[me],
        rows=[
            DifferentialRowOut(**dict(row), **dict(labels[row.element_id]))
            for row in comparison.rows
        ],
    )


# --- GET /leagues/{id}/entries/{entry_id}/squad ---


class ComparedEntry(EntryRef):
    active_chip: ChipName | None  # null is "no chip played", never "not known"


class ComparedPick(PlayerLabel):
    element_id: int
    squad_slot: int
    multiplier: int
    is_captain: bool
    is_vice_captain: bool
    shared: bool  # in both squads of 15, whatever the multipliers


class RivalSquadResponse(Envelope):
    generated_at: UtcDateTime
    league: LeagueRef
    rival: ComparedEntry
    me: ComparedEntry
    rival_picks: list[ComparedPick]
    my_picks: list[ComparedPick]
    shared_element_ids: list[int]


def _own_entry() -> ApiError:
    problem = {"param": "entry_id", "location": "path", "message": "that is your own entry"}
    message = f"{problem['param']}: {problem['message']}"
    return ApiError("validation_error", 422, message, {"errors": [problem]})


async def _read_squads(
    session: AsyncSession, gameweek: int, manager_ids: Iterable[int]
) -> dict[int, list[GameweekPick]]:
    """The picks of each manager whose whole squad is stored, by slot."""
    rows = await session.exec(
        select(GameweekPick)
        .where(GameweekPick.gameweek == gameweek, col(GameweekPick.manager_id).in_(manager_ids))
        .order_by(col(GameweekPick.position))
    )
    squads: defaultdict[int, list[GameweekPick]] = defaultdict(list)
    for pick in rows:
        squads[pick.manager_id].append(pick)
    return {manager: picks for manager, picks in squads.items() if len(picks) == SQUAD_SIZE}


async def _read_chips(
    session: AsyncSession, gameweek: int, manager_ids: Iterable[int]
) -> dict[int, ChipName | None]:
    """The chip each manager played. One whose gameweek is not stored is left out."""
    rows = await session.exec(
        select(ManagerGameweek).where(
            ManagerGameweek.gameweek == gameweek,
            col(ManagerGameweek.manager_id).in_(manager_ids),
        )
    )
    return {row.manager_id: row.active_chip for row in rows}


@router.get("/leagues/{id}/entries/{entry_id}/squad")
async def get_rival_squad(
    request: Request,
    upstream_down: UpstreamDownDep,
    league_id: LeagueId,
    entry_id: Annotated[int, Path(ge=1)],
    gw: RequestedGameweek = None,
) -> RivalSquadResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    state = request.app.state
    async with open_session(state.engine) as session:
        # Without a stored squad there is no "me" yet, and the league below is not found.
        if (await session.exec(select(Manager.id).where(Manager.is_me))).first() == entry_id:
            raise _own_entry()
        league = await _read_analysed_league(session, league_id, state.settings.league_size_cap)
        gameweek = gw or await current_gameweek(session, now)
        entries = await _read_entries(session, league_id, gameweek)
        history = await read_league_history(session, league_id, gameweek)
        run = history.last_complete or history.newest
        if run is None or not await _has_picks(session, gameweek, entries):
            raise _no_league_data(league_id, gameweek)

        me = await read_my_id(session)
        compared = [manager for manager in (me, entry_id) if manager in entries]
        squads = await _read_squads(session, gameweek, compared)
        chips = await _read_chips(session, gameweek, compared)
        # Picks and chip are stored together, so a squad without its chip row is not whole.
        whole = squads.keys() & chips.keys()
        if me not in whole:
            raise _my_picks_missing(league_id, gameweek, me)
        if entry_id not in entries:
            raise ApiError(
                "entry_not_in_league",
                404,
                f"entry {entry_id} is not in league {league_id} in gameweek {gameweek}",
                {"league_id": league_id, "entry_id": entry_id},
            )
        if entry_id not in whole:
            raise ApiError(
                "comparison_target_missing_picks",
                409,
                f"picks for entry {entry_id} are not stored for gameweek {gameweek}, "
                "so no comparison can be made",
                {
                    "league_id": league_id,
                    "gameweek": gameweek,
                    "entry_id": entry_id,
                    "compared_against": "entry",
                },
            )
        mine, theirs = ({pick.element_id for pick in squads[m]} for m in (me, entry_id))
        labels = await _read_labels(session, mine | theirs)

    shared = mine & theirs

    def compared_entry(manager_id: int) -> ComparedEntry:
        return ComparedEntry(**dict(entries[manager_id]), active_chip=chips[manager_id])

    def compared_picks(manager_id: int) -> list[ComparedPick]:
        return [
            ComparedPick(
                **dict(labels[pick.element_id]),
                element_id=pick.element_id,
                squad_slot=pick.position,
                multiplier=pick.multiplier,
                is_captain=pick.is_captain,
                is_vice_captain=pick.is_vice_captain,
                shared=pick.element_id in shared,
            )
            for pick in squads[manager_id]
        ]

    stale = compute_stale([history], upstream_down=upstream_down, now=now, check_refresh=True)
    return RivalSquadResponse(
        gameweek=gameweek,
        # While the first run is still going there is no finish time, so its start is used.
        generated_at=run.finished_at or run.started_at,
        status=status_of(stale, None),
        partial=None,  # both squads are whole, or one of them is an error above
        stale=stale,
        league=league,
        rival=compared_entry(entry_id),
        me=compared_entry(me),
        rival_picks=compared_picks(entry_id),
        my_picks=compared_picks(me),
        shared_element_ids=sorted(shared),
    )
