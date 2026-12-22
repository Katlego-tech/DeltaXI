"""GET /me: my entry, my squad as of the last deadline, my chips and my leagues."""

from collections import Counter
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import distinct_on
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.leagues import skip_reason_of
from app.api.report import no_squad_yet
from app.db import open_session
from app.errors import ApiError
from app.freshness import (
    UpstreamDownDep,
    compute_stale,
    read_entry_history,
    read_run_history,
    status_of,
)
from app.gameweeks import current_gameweek
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Gameweek,
    GameweekPick,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    ManagerGameweek,
    MiniLeague,
    Player,
    PlayerGameweekSnapshot,
    RunKind,
    Team,
)
from app.report.facts import LAST_GAMEWEEK, chips_available
from app.schemas import Envelope, LeagueRef, LeaguesSummary, SquadPick, UtcDateTime

router = APIRouter()

LEAGUE_ORDER = [
    LeagueEligibility.eligible,
    LeagueEligibility.skipped_size,
    LeagueEligibility.skipped_public,
]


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
        current = await current_gameweek(session, now)
        me = (await session.exec(select(Manager).where(Manager.is_me))).first()
        entry = await read_entry_history(session, me.id if me else None)
        run = entry.last_complete
        if (
            current == 0
            or me is None
            or run is None
            or run.gameweek is None
            or run.finished_at is None
        ):
            raise await no_squad_yet(session, entry, current, now)

        # After a deadline the last squad is served until the new one is ingested. What comes next
        # is counted from the deadline that has passed, whichever squad is served.
        squad_gameweek = run.gameweek
        next_gameweek = current + 1 if current < LAST_GAMEWEEK else None
        upcoming = await session.get(Gameweek, next_gameweek) if next_gameweek else None
        plays = await session.exec(
            select(ChipPlay).where(ChipPlay.manager_id == me.id).order_by(col(ChipPlay.gameweek))
        )
        chips_played = plays.all()
        windows = await session.exec(select(ChipWindow))
        reference = (await read_run_history(session, RunKind.reference)).last_complete
        stale = compute_stale(
            [await read_entry_history(session, me.id, squad_gameweek)],
            upstream_down=upstream_down,
            now=now,
            check_refresh=True,
            awaited_since=run.finished_at if current > squad_gameweek else None,
            bootstrap_fetched_at=reference.finished_at if reference else None,
        )
        return MeResponse(
            gameweek=squad_gameweek,
            generated_at=run.finished_at,
            status=status_of(stale, None),
            partial=None,  # no league metrics are read
            stale=stale,
            squad_as_of_gameweek=squad_gameweek,
            next_gameweek=next_gameweek,
            next_deadline_time=upcoming.deadline_time if upcoming else None,
            entry=await _read_entry(session, me, squad_gameweek),
            picks=await _read_squad(session, me.id, squad_gameweek),
            chips_available=chips_available(windows, chips_played, next_gameweek)
            if next_gameweek
            else [],
            chips_played=[
                ChipPlayOut(name=play.name, gameweek=play.gameweek, played_at=play.played_at)
                for play in chips_played
            ],
            leagues=await read_leagues_summary(
                session, me.id, squad_gameweek, request.app.state.settings.league_size_cap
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
    session: AsyncSession, me: int, gameweek: int, size_cap: int
) -> LeaguesSummary:
    """Every stored league. One is analysed when its standings of `gameweek` list me.

    My own picks of that gameweek are stored, so its metrics can then be computed.
    """
    leagues = (await session.exec(select(MiniLeague))).all()
    ingested = set(
        await session.exec(
            select(LeagueEntry.league_id).where(
                LeagueEntry.manager_id == me, LeagueEntry.gameweek == gameweek
            )
        )
    )
    counts = Counter(league.eligibility for league in leagues)
    return LeaguesSummary(
        size_cap=size_cap,
        eligible_count=counts[LeagueEligibility.eligible],
        skipped_public_count=counts[LeagueEligibility.skipped_public],
        skipped_size_count=counts[LeagueEligibility.skipped_size],
        leagues=[
            LeagueRef(
                league_id=league.id,
                name=league.name,
                eligibility=league.eligibility,
                size=league.size,
                size_cap=size_cap,
                skip_reason=skip_reason_of(league, size_cap),
                analysed=league.eligibility == LeagueEligibility.eligible and league.id in ingested,
            )
            for league in sorted(
                leagues, key=lambda league: (LEAGUE_ORDER.index(league.eligibility), league.id)
            )
        ],
    )
