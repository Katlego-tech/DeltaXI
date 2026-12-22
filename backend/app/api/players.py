"""GET /players/{element_id}: one player's figures, and who owns the player in my leagues."""

import asyncio
from collections import defaultdict
from collections.abc import Collection
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.leagues import MAX_STORED_ID, EntryRef
from app.api.report import no_squad_yet, not_ready
from app.db import open_session
from app.errors import ApiError
from app.freshness import (
    UpstreamDownDep,
    compute_stale,
    partial_info,
    read_entry_history,
    read_league_history,
    read_run_history,
    status_of,
)
from app.gameweeks import current_gameweek, read_squad_from_gameweek
from app.metrics import LeagueAssetMetric, LeagueMetrics, MissingPicksError, NoPicksError
from app.models import (
    GameweekPick,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    MiniLeague,
    Player,
    PlayerGameweekSnapshot,
    PlayerStatus,
    RunKind,
    Team,
)
from app.narrative.report_summary import stored_facts
from app.report.facts import LAST_GAMEWEEK, PlayerFacts, UtcTimestamp
from app.schemas import Envelope, LeagueRef, PositionName, UtcDateTime
from app.snapshots import compute_metrics, read_report, read_snapshot

router = APIRouter()


class PlayerProfile(BaseModel):
    """What FPL says about any player, in my squad or not. Field names as in `PlayerFacts`."""

    element_id: int
    web_name: str
    first_name: str
    second_name: str
    team_id: int
    team_short_name: str
    team_name: str
    position: PositionName
    now_cost: int
    cost_change_event: int
    form: Decimal
    selected_by_percent: Decimal
    ep_next: Decimal | None  # FPL's figure, not ours
    status: PlayerStatus
    chance_of_playing_next_round: int | None  # null is "no news", never 100
    news: str
    news_added: UtcTimestamp | None
    transfers_in_event: int
    transfers_out_event: int
    net_transfers_event: int


class LeagueOwner(EntryRef):
    """An entry with the player in its squad of 15."""

    multiplier: int
    squad_slot: int
    is_captain: bool
    is_vice_captain: bool
    is_me: bool


class PlayerLeagueView(BaseModel):
    league: LeagueRef
    gameweek: int
    computed_at: UtcDateTime
    metrics_status: Literal["complete", "partial"]
    n_entries: int
    expected_entries: int
    missing_entry_ids: list[int]
    asset: LeagueAssetMetric | None  # null when no entry has the player
    owners: list[LeagueOwner]


class PlayerResponse(Envelope):
    generated_at: UtcDateTime
    squad_as_of_gameweek: int
    squad_from_gameweek: int
    player: PlayerProfile
    in_my_squad: bool
    squad_facts: PlayerFacts | None  # null when not in my squad, or when no report has them
    leagues: list[PlayerLeagueView]


@router.get("/players/{element_id}")
async def get_player(
    request: Request,
    upstream_down: UpstreamDownDep,
    element_id: Annotated[int, Path(ge=1)],
) -> PlayerResponse:
    now = datetime.now(UTC).replace(microsecond=0)
    state = request.app.state
    async with open_session(state.engine) as session:
        player = await session.get(Player, element_id) if element_id <= MAX_STORED_ID else None
        if player is None:
            message = f"no player has the id {element_id}"
            raise ApiError("player_not_found", 404, message, {"element_id": element_id})

        current = await current_gameweek(session, now)
        me = (await session.exec(select(Manager.id).where(Manager.is_me))).first()
        entry = await read_entry_history(session, me)
        squad = entry.last_complete
        if current == 0 or me is None or squad is None or squad.gameweek is None:
            raise await no_squad_yet(session, entry, current, now)

        # After a deadline the last squad is served until the new one is ingested.
        squad_gameweek = squad.gameweek
        gameweek = min(squad_gameweek + 1, LAST_GAMEWEEK)
        snapshot = await session.get(PlayerGameweekSnapshot, (element_id, gameweek))
        if snapshot is None:
            missing = f"snapshot of player {element_id} for gameweek {gameweek}"
            message = f"the player cannot be shown: {missing} is missing"
            raise ApiError("data_incomplete", 503, message, {"missing": missing})
        profile = _profile(player, await session.get_one(Team, player.team_id), snapshot)

        squad_from = await _read_squad_from(session, me, squad_gameweek)
        in_my_squad = await session.get(GameweekPick, (me, squad_from, element_id)) is not None
        squad_facts = None
        if in_my_squad:
            squad_facts = await _read_squad_facts(session, me, squad_gameweek + 1, element_id)

        leagues = await _read_leagues(session, state.redis, squad_gameweek, now)
        owners = await _read_owners(
            session, element_id, squad_gameweek, [league.id for league, _ in leagues], me
        )
        histories = [await read_run_history(session, RunKind.reference)]
        for league, _ in leagues:
            histories.append(await read_league_history(session, league.id, squad_gameweek))

    size_cap = state.settings.league_size_cap
    stale = compute_stale(
        histories,
        upstream_down=upstream_down,
        now=now,
        check_refresh=True,
        awaited_since=squad.finished_at if current > squad_gameweek else None,
    )
    partial = partial_info([metrics for _, metrics in leagues])
    return PlayerResponse(
        gameweek=gameweek,
        generated_at=snapshot.captured_at,
        status=status_of(stale, partial),
        partial=partial,
        stale=stale,
        squad_as_of_gameweek=squad_gameweek,
        squad_from_gameweek=squad_from,
        player=profile,
        in_my_squad=in_my_squad,
        squad_facts=squad_facts,
        leagues=[
            _league_view(league, metrics, element_id, owners[league.id], size_cap)
            for league, metrics in leagues
        ],
    )


def _profile(player: Player, team: Team, snapshot: PlayerGameweekSnapshot) -> PlayerProfile:
    return PlayerProfile(
        element_id=player.id,
        web_name=player.web_name,
        first_name=player.first_name,
        second_name=player.second_name,
        team_id=team.id,
        team_short_name=team.short_name,
        team_name=team.name,
        position=player.position,
        now_cost=snapshot.now_cost,
        cost_change_event=snapshot.cost_change_event,
        form=snapshot.form,
        selected_by_percent=snapshot.selected_by_percent,
        ep_next=snapshot.ep_next,
        status=snapshot.status,
        chance_of_playing_next_round=snapshot.chance_of_playing_next_round,
        news=snapshot.news,
        news_added=snapshot.news_added,
        transfers_in_event=snapshot.transfers_in_event,
        transfers_out_event=snapshot.transfers_out_event,
        net_transfers_event=snapshot.transfers_in_event - snapshot.transfers_out_event,
    )


async def _read_squad_from(session: AsyncSession, me: int, gameweek: int) -> int:
    """The gameweek my squad is from. Raises the `ApiError` for a squad that is not stored."""
    squad_from = await read_squad_from_gameweek(session, me, gameweek)
    if squad_from is None:
        what = f"squad held after gameweek {gameweek}"
        raise not_ready(what, f"the {what} is not known yet")
    if squad_from != gameweek:  # the entry run of a gameweek stores the squad of that one
        mine = select(GameweekPick.element_id).where(
            GameweekPick.manager_id == me, GameweekPick.gameweek == squad_from
        )
        if (await session.exec(mine.limit(1))).first() is None:
            what = f"squad of gameweek {squad_from}"
            raise not_ready(what, f"the {what} has not been fetched from FPL yet")
    return squad_from


async def _read_squad_facts(
    session: AsyncSession, me: int, gameweek: int, element_id: int
) -> PlayerFacts | None:
    """The player's facts in the newest report on `gameweek`, or None when none is stored."""
    report = await read_report(session, me, gameweek)
    facts = stored_facts(report) if report else None
    return facts.players.get(str(element_id)) if facts else None


async def _read_leagues(
    session: AsyncSession, redis: Redis, gameweek: int, now: datetime
) -> list[tuple[MiniLeague, LeagueMetrics]]:
    """My eligible leagues that have metrics for `gameweek`, by id."""
    eligible = select(MiniLeague).where(MiniLeague.eligibility == LeagueEligibility.eligible)
    leagues = (await session.exec(eligible.order_by(col(MiniLeague.id)))).all()
    # Together, so that a Redis that does not answer costs one time limit and not one per league.
    snapshots = await asyncio.gather(
        *(read_snapshot(redis, league.id, gameweek) for league in leagues)
    )
    analysed = []
    for league, stored in zip(leagues, snapshots, strict=True):
        try:
            metrics = stored or await compute_metrics(session, league.id, gameweek, now)
        except NoPicksError, MissingPicksError:
            continue
        analysed.append((league, metrics))
    return analysed


async def _read_owners(
    session: AsyncSession,
    element_id: int,
    gameweek: int,
    league_ids: Collection[int],
    me: int,
) -> defaultdict[int, list[LeagueOwner]]:
    """The entries of each league that have the player: highest multiplier first, then by rank."""
    rows = await session.exec(
        select(LeagueEntry, Manager, GameweekPick)
        .join(Manager, col(Manager.id) == LeagueEntry.manager_id)
        .join(GameweekPick, col(GameweekPick.manager_id) == LeagueEntry.manager_id)
        .where(
            col(LeagueEntry.league_id).in_(league_ids),
            LeagueEntry.gameweek == gameweek,
            GameweekPick.gameweek == gameweek,
            GameweekPick.element_id == element_id,
        )
        .order_by(
            col(GameweekPick.multiplier).desc(), col(LeagueEntry.rank), col(LeagueEntry.manager_id)
        )
    )
    owners: defaultdict[int, list[LeagueOwner]] = defaultdict(list)
    for entry, manager, pick in rows:
        owners[entry.league_id].append(
            LeagueOwner(
                manager_id=manager.id,
                entry_name=manager.entry_name,
                player_name=manager.player_name,
                rank=entry.rank,
                total=entry.total,
                multiplier=pick.multiplier,
                squad_slot=pick.position,
                is_captain=pick.is_captain,
                is_vice_captain=pick.is_vice_captain,
                is_me=manager.id == me,
            )
        )
    return owners


def _league_view(
    league: MiniLeague,
    metrics: LeagueMetrics,
    element_id: int,
    owners: list[LeagueOwner],
    size_cap: int,
) -> PlayerLeagueView:
    # A run in progress may have stored picks that these metrics do not count yet.
    uncounted = set(metrics.missing_entry_ids)
    return PlayerLeagueView(
        league=LeagueRef(
            league_id=league.id,
            name=league.name,
            eligibility=league.eligibility,
            size=league.size,
            size_cap=size_cap,
            skip_reason=None,
            analysed=True,
        ),
        gameweek=metrics.gameweek,
        computed_at=metrics.computed_at,
        metrics_status=metrics.status,
        n_entries=metrics.n_entries,
        expected_entries=metrics.expected_entries,
        missing_entry_ids=metrics.missing_entry_ids,
        asset=next((asset for asset in metrics.assets if asset.element_id == element_id), None),
        owners=[owner for owner in owners if owner.manager_id not in uncounted],
    )
