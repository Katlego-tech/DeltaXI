"""GET /me: my entry, my squad as of the last deadline, my chips and my leagues."""

from collections import Counter
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import distinct_on
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.leagues import in_listed_order, league_ref
from app.api.squad_run import read_squad_run
from app.db import open_session
from app.errors import ApiError
from app.freshness import UpstreamDownDep, read_ingested_gameweeks, status_of
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Gameweek,
    GameweekPick,
    LeagueEligibility,
    Manager,
    ManagerGameweek,
    MiniLeague,
    Player,
    PlayerGameweekSnapshot,
    Team,
)
from app.report.facts import LAST_GAMEWEEK, chips_available
from app.schemas import Envelope, LeaguesSummary, SquadPick, UtcDateTime

router = APIRouter()


class MeEntry(BaseModel):
    manager_id: int
    entry_name: str
    player_name: str
    points: int
    total_points: int
    rank: int | None
    overall_rank: int | None
    bank: int  # tenths of £m, like squad_value
    squad_value: int
    event_transfers: int
    event_transfers_cost: int
    points_on_bench: int
    active_chip: ChipName | None


class ChipPlayOut(BaseModel):
    name: ChipName
    gameweek: int
    played_at: UtcDateTime


class MeResponse(Envelope):
    generated_at: UtcDateTime
    squad_as_of_gameweek: int
    next_gameweek: int | None
    next_deadline_time: UtcDateTime | None
    entry: MeEntry
    picks: list[SquadPick]
    chips_available: list[ChipName]
    chips_played: list[ChipPlayOut]
    leagues: LeaguesSummary


@router.get("/me")
async def get_me(request: Request, upstream_down: UpstreamDownDep) -> MeResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    async with open_session(request.app.state.engine) as session:
        squad = await read_squad_run(session, now, upstream_down=upstream_down)
        me, current = squad.me, squad.current
        # What comes next is counted from the deadline that has passed, whichever squad is served.
        next_gameweek = current + 1 if current < LAST_GAMEWEEK else None
        upcoming = await session.get(Gameweek, next_gameweek) if next_gameweek else None
        plays = await session.exec(
            select(ChipPlay).where(ChipPlay.manager_id == me.id).order_by(col(ChipPlay.gameweek))
        )
        chips_played = plays.all()
        windows = await session.exec(select(ChipWindow))
        return MeResponse(
            gameweek=squad.gameweek,
            generated_at=squad.finished_at,
            status=status_of(squad.stale, None),
            partial=None,  # no league metrics are read
            stale=squad.stale,
            squad_as_of_gameweek=squad.gameweek,
            next_gameweek=next_gameweek,
            next_deadline_time=upcoming.deadline_time if upcoming else None,
            entry=await _read_entry(session, me, squad.gameweek),
            picks=await _read_squad(session, me.id, squad.gameweek),
            chips_available=chips_available(windows, chips_played, next_gameweek)
            if next_gameweek
            else [],
            chips_played=[
                ChipPlayOut(name=play.name, gameweek=play.gameweek, played_at=play.played_at)
                for play in chips_played
            ],
            leagues=await read_leagues_summary(
                session, squad.gameweek, request.app.state.settings.league_size_cap
            ),
        )


async def _read_entry(session: AsyncSession, me: Manager, gameweek: int) -> MeEntry:
    row = await session.get_one(ManagerGameweek, (me.id, gameweek))
    return MeEntry(
        manager_id=me.id,
        entry_name=me.entry_name,
        player_name=me.player_name,
        points=row.points,
        total_points=row.total_points,
        rank=row.rank,
        overall_rank=row.overall_rank,
        bank=row.bank,
        squad_value=row.value,
        event_transfers=row.event_transfers,
        event_transfers_cost=row.event_transfers_cost,
        points_on_bench=row.points_on_bench,
        active_chip=row.active_chip,
    )


async def _read_squad(session: AsyncSession, me: int, gameweek: int) -> list[SquadPick]:
    """The stored picks in slot order, each with the newest stored data about the player."""
    rows = (
        await session.exec(
            select(GameweekPick, Player, Team)
            .join(Player, col(Player.id) == GameweekPick.element_id)
            .join(Team, col(Team.id) == Player.team_id)
            .where(GameweekPick.manager_id == me, GameweekPick.gameweek == gameweek)
            .order_by(col(GameweekPick.position))
        )
    ).all()
    player_id = col(PlayerGameweekSnapshot.player_id)
    newest = await session.exec(
        select(PlayerGameweekSnapshot)
        .ext(distinct_on(player_id))
        .where(player_id.in_([player.id for _, player, _ in rows]))
        .order_by(player_id, col(PlayerGameweekSnapshot.gameweek).desc())
    )
    snapshots = {snapshot.player_id: snapshot for snapshot in newest}
    squad = []
    for pick, player, team in rows:
        snapshot = snapshots.get(player.id)
        if snapshot is None:
            missing = f"snapshot of player {player.id}"
            message = f"your squad cannot be shown: {missing} is missing"
            raise ApiError("data_incomplete", 503, message, {"missing": missing})
        squad.append(
            SquadPick(
                element_id=player.id,
                web_name=player.web_name,
                first_name=player.first_name,
                second_name=player.second_name,
                team_id=team.id,
                team_short_name=team.short_name,
                team_name=team.name,
                position=player.position,
                squad_slot=pick.position,
                multiplier=pick.multiplier,
                is_captain=pick.is_captain,
                is_vice_captain=pick.is_vice_captain,
                now_cost=snapshot.now_cost,
                status=snapshot.status,
                chance_of_playing_next_round=snapshot.chance_of_playing_next_round,
                news=snapshot.news,
            )
        )
    return squad


async def read_leagues_summary(
    session: AsyncSession, gameweek: int, size_cap: int
) -> LeaguesSummary:
    """Every stored league, and whether it has been ingested for `gameweek`."""
    leagues = (await session.exec(select(MiniLeague))).all()
    ingested = await read_ingested_gameweeks(session, up_to=gameweek)
    counts = Counter(league.eligibility for league in leagues)
    return LeaguesSummary(
        size_cap=size_cap,
        eligible_count=counts[LeagueEligibility.eligible],
        skipped_public_count=counts[LeagueEligibility.skipped_public],
        skipped_size_count=counts[LeagueEligibility.skipped_size],
        leagues=[
            league_ref(
                league,
                size_cap,
                analysed=league.eligibility == LeagueEligibility.eligible
                and ingested.get(league.id) == gameweek,
            )
            for league in in_listed_order(leagues)
        ],
    )
