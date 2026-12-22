"""GET /leagues/{id}/...: what a private league owns and how I compare with it."""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import open_session
from app.errors import ApiError
from app.freshness import (
    UpstreamDownDep,
    compute_stale,
    partial_info,
    read_league_history,
    status_of,
)
from app.gameweeks import current_gameweek
from app.metrics import LeagueAssetMetric, MissingPicksError, NoPicksError
from app.models import GameweekPick, LeagueEligibility, MiniLeague, Player, Team
from app.schemas import Envelope, LeagueRef, PositionName, UtcDateTime
from app.snapshots import compute_metrics, read_my_id, read_snapshot

router = APIRouter()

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


def _skip_reason(league: MiniLeague, size_cap: int) -> str | None:
    match league.eligibility:
        case LeagueEligibility.eligible:
            return None
        case LeagueEligibility.skipped_public:
            return "skipped — public league"
        case LeagueEligibility.skipped_size:
            return f"skipped — {league.size} entries exceeds the cap of {size_cap}"


async def _read_analysed_league(session: AsyncSession, league_id: int, size_cap: int) -> LeagueRef:
    """The league, or the error that says why it has no metrics."""
    league = await session.get(MiniLeague, league_id)
    if league is None:
        message = f"league {league_id} is not one of yours"
        raise ApiError("league_not_found", 404, message, {"league_id": league_id})
    skip_reason = _skip_reason(league, size_cap)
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
    return LeagueRef(
        league_id=league_id,
        name=league.name,
        eligibility=league.eligibility,
        size=league.size,
        size_cap=size_cap,
        skip_reason=None,
        analysed=True,
    )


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
        f"your picks for gameweek {gameweek} are not stored, so league {league_id} "
        "cannot be compared with your squad",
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
