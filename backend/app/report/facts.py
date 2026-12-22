"""The squad report's facts and flags, computed from stored rows alone.

`build_squad_facts` reads the rows and `derive_facts` turns them into `SquadFacts`. Nothing here
calls FPL, reads the clock or fills in a missing value: incomplete data raises.
"""

import hashlib
import json
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
)
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.gameweeks import squad_from_gameweek
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Fixture,
    GameweekPick,
    IngestionRun,
    Manager,
    ManagerGameweek,
    ManagerTransfer,
    Player,
    PlayerGameweekSnapshot,
    PlayerStatus,
    Position,
    RunKind,
    RunStatus,
    Team,
)
from app.numbers import fdr_average
from app.schemas import PositionName

LAST_GAMEWEEK = 38
SQUAD_SIZE = 15
STARTERS = 11  # slots 1 to 11, then the bench
# FPL's `game_settings.transfers_sell_on_fee`: the share of a price rise it keeps on a sale.
TRANSFERS_SELL_ON_FEE = Decimal("0.5")


class NoSquadYet(Exception):
    """No picks are stored for the squad the manager holds."""


class GameweekOutOfRange(ValueError):
    """The report gameweek is not one of the season's."""


class IncompleteData(Exception):
    """A row the facts need is not stored. `missing` names it."""

    _PREFIX = "incomplete data: "

    def __init__(self, missing: str) -> None:
        super().__init__(f"{self._PREFIX}{missing}")
        self.missing = missing

    @classmethod
    def missing_in(cls, error: str) -> str | None:
        """What was missing, from the text of this error on a run; None for any other text."""
        return error.removeprefix(cls._PREFIX) if error.startswith(cls._PREFIX) else None


# --- The facts ---


UtcTimestamp = Annotated[AwareDatetime, AfterValidator(lambda moment: moment.astimezone(UTC))]


class PurchaseSource(StrEnum):
    transfer = "transfer"
    season_start = "season_start"
    unknown = "unknown"


class FlagKind(StrEnum):
    """In the order a player's flags are listed."""

    injured = "injured"
    suspended = "suspended"
    unavailable = "unavailable"
    doubtful = "doubtful"
    blank = "blank"
    tough_run = "tough_run"


class _Facts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FixtureFact(_Facts):
    fixture_id: int
    gameweek: int
    kickoff_time: UtcTimestamp | None
    opponent_team_id: int
    opponent_short_name: str
    venue: Literal["H", "A"]
    fdr: int  # for this player's team


class PlayerFacts(_Facts):
    element_id: int
    web_name: str
    first_name: str
    second_name: str
    team_id: int
    team_short_name: str
    team_name: str
    position: PositionName
    squad_slot: int
    multiplier: int
    is_captain: bool
    is_vice_captain: bool
    form: Decimal
    selected_by_percent: Decimal
    ep_next: Decimal | None  # FPL's figure, not ours
    status: PlayerStatus
    chance_of_playing_next_round: int | None  # null is "no news", never 100
    news: str
    news_added: UtcTimestamp | None
    now_cost: int
    cost_change_event: int
    transfers_in_event: int
    transfers_out_event: int
    net_transfers_event: int
    fixtures: list[FixtureFact]
    fixture_counts: Mapping[str, int]
    next3_avg_fdr: str | None
    next5_avg_fdr: str | None
    prev5_avg_fdr: str | None


class HoldingFacts(_Facts):
    element_id: int
    purchase_source: PurchaseSource
    purchase_gameweek: int
    purchase_cost: int | None
    sell_cost: int | None  # ours, by FPL's sell-on rule


class Flag(_Facts):
    kind: FlagKind
    element_id: int
    reason: str
    fact_refs: list[str]  # JSON Pointers into SquadFacts


class FactsSource(_Facts):
    bootstrap_fetched_at: UtcTimestamp
    fixtures_fetched_at: UtcTimestamp
    picks_fetched_at: UtcTimestamp


class SquadFacts(_Facts):
    manager_id: int
    gameweek: int
    squad_as_of_gameweek: int
    squad_from_gameweek: int  # an earlier one after a Free Hit: the players are its lineup
    bank: int
    squad_value: int
    overall_rank: int | None
    chips_available: list[ChipName]
    players: Mapping[str, PlayerFacts]
    holdings: Mapping[str, HoldingFacts]
    flags: list[Flag]
    source: FactsSource


def facts_hash(facts: SquadFacts) -> str:
    """Identifies the facts themselves: when they were fetched does not count."""
    payload = facts.model_dump(mode="json", exclude={"source"})
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReportWindows(_Facts):
    short: int  # gameweeks behind next3_avg_fdr
    long: int  # and behind next5_avg_fdr


class ReportCounts(_Facts):
    """Counts over the facts, so that a sentence can cite them like any other fact."""

    players: int
    starters: int
    bench: int
    players_by_position: Mapping[str, int]
    flags_total: int
    flags_by_kind: Mapping[FlagKind, int]
    windows: ReportWindows


def report_counts(facts: SquadFacts) -> ReportCounts:
    players = facts.players.values()
    starters = sum(player.squad_slot <= STARTERS for player in players)
    positions = Counter(player.position for player in players)
    kinds = Counter(flag.kind for flag in facts.flags)
    return ReportCounts(
        players=len(players),
        starters=starters,
        bench=len(players) - starters,
        players_by_position={position.name: positions[position] for position in Position},
        flags_total=len(facts.flags),
        flags_by_kind={kind: kinds[kind] for kind in FlagKind},
        windows=ReportWindows(short=3, long=5),
    )


# --- Reading ---


@dataclass(frozen=True)
class StoredRows:
    """Everything the facts of one report are derived from."""

    manager: Manager
    manager_gameweek: ManagerGameweek  # of the gameweek before the report's
    squad_gameweek: ManagerGameweek  # of the gameweek the picks are from
    picks: list[GameweekPick]
    players: dict[int, Player]
    teams: dict[int, Team]
    snapshots: dict[int, PlayerGameweekSnapshot]
    fixtures: list[Fixture]
    chip_windows: list[ChipWindow]
    chip_plays: list[ChipPlay]
    transfers: list[ManagerTransfer]
    picks_fetched_at: datetime


async def build_squad_facts(
    session: AsyncSession, manager_id: int, gw: int, *, tough_run_fdr: Decimal
) -> SquadFacts:
    """The facts for the report on gameweek `gw`, about the squad held since the last deadline.

    Raises `GameweekOutOfRange`, `NoSquadYet` or `IncompleteData`.
    """
    if not 1 <= gw <= LAST_GAMEWEEK:
        raise GameweekOutOfRange(f"gameweek {gw} is not between 1 and {LAST_GAMEWEEK}")
    rows = await _read_rows(session, manager_id, gw)
    return derive_facts(rows, gw, tough_run_fdr=tough_run_fdr)


async def _read_rows(session: AsyncSession, manager_id: int, gw: int) -> StoredRows:
    as_of = gw - 1
    manager = await session.get(Manager, manager_id)
    if manager is None:
        raise NoSquadYet(f"no picks for manager {manager_id} in gameweek {as_of}")
    chip_plays = (
        await session.exec(select(ChipPlay).where(ChipPlay.manager_id == manager_id))
    ).all()
    squad_gw = _squad_from(manager, chip_plays, as_of)
    picks = (
        await session.exec(
            select(GameweekPick).where(
                GameweekPick.manager_id == manager_id, GameweekPick.gameweek == squad_gw
            )
        )
    ).all()
    if not picks:
        raise NoSquadYet(f"no picks for manager {manager_id} in gameweek {squad_gw}")

    picks_fetched_at = (
        await session.exec(
            select(IngestionRun.finished_at)
            .where(
                IngestionRun.kind == RunKind.entry,
                IngestionRun.status == RunStatus.complete,
                IngestionRun.target_id == manager_id,
                IngestionRun.gameweek == as_of,
                col(IngestionRun.finished_at).is_not(None),
            )
            .order_by(col(IngestionRun.started_at).desc())
            .limit(1)
        )
    ).first()
    if picks_fetched_at is None:
        raise IncompleteData(f"complete entry run for manager {manager_id} in gameweek {as_of}")
    manager_gameweek = await _read_numbers(session, manager_id, as_of)
    squad_gameweek = await _read_numbers(session, manager_id, squad_gw)

    element_ids = [pick.element_id for pick in picks]
    players = await session.exec(select(Player).where(col(Player.id).in_(element_ids)))
    snapshots = await session.exec(
        select(PlayerGameweekSnapshot).where(
            col(PlayerGameweekSnapshot.player_id).in_(element_ids),
            PlayerGameweekSnapshot.gameweek == gw,
        )
    )
    # Five gameweeks back and five ahead; a fixture without a gameweek is never in range.
    fixtures = await session.exec(
        select(Fixture).where(col(Fixture.gameweek).between(as_of - 4, as_of + 5))
    )
    transfers = await session.exec(
        select(ManagerTransfer).where(ManagerTransfer.manager_id == manager_id)
    )
    return StoredRows(
        manager=manager,
        manager_gameweek=manager_gameweek,
        squad_gameweek=squad_gameweek,
        picks=list(picks),
        players={player.id: player for player in players},
        teams={team.id: team for team in await session.exec(select(Team))},
        snapshots={snapshot.player_id: snapshot for snapshot in snapshots},
        fixtures=list(fixtures),
        chip_windows=list(await session.exec(select(ChipWindow))),
        chip_plays=list(chip_plays),
        transfers=list(transfers),
        picks_fetched_at=picks_fetched_at,
    )


async def _read_numbers(session: AsyncSession, manager_id: int, gameweek: int) -> ManagerGameweek:
    row = await session.get(ManagerGameweek, (manager_id, gameweek))
    if row is None:
        raise IncompleteData(f"bank, value and rank of manager {manager_id} in gameweek {gameweek}")
    return row


def _started_event(manager: Manager) -> int:
    if manager.started_event is None:
        raise IncompleteData(f"started_event of manager {manager.id}")
    return manager.started_event


def _squad_from(manager: Manager, chip_plays: Iterable[ChipPlay], as_of: int) -> int:
    squad_gw = squad_from_gameweek(chip_plays, _started_event(manager), as_of)
    if squad_gw is None:
        raise NoSquadYet(f"manager {manager.id} holds no squad after gameweek {as_of}")
    return squad_gw


# --- Deriving ---


def derive_facts(rows: StoredRows, gw: int, *, tough_run_fdr: Decimal) -> SquadFacts:
    """The facts as a pure function of the stored rows."""
    if len(rows.picks) != SQUAD_SIZE:
        raise IncompleteData(f"{SQUAD_SIZE} picks (found {len(rows.picks)})")
    if not any(fixture.gameweek == gw for fixture in rows.fixtures):
        # Without this an empty schedule would read as a blank for every team.
        raise IncompleteData(f"fixtures of gameweek {gw}")

    squad_gw = _squad_from(rows.manager, rows.chip_plays, gw - 1)
    picks = sorted(rows.picks, key=lambda pick: pick.position)
    players = {str(pick.element_id): _player_facts(rows, pick, gw) for pick in picks}
    return SquadFacts(
        manager_id=rows.manager.id,
        gameweek=gw,
        squad_as_of_gameweek=gw - 1,
        squad_from_gameweek=squad_gw,
        bank=rows.squad_gameweek.bank,
        squad_value=rows.squad_gameweek.value,
        overall_rank=rows.manager_gameweek.overall_rank,
        chips_available=chips_available(rows.chip_windows, rows.chip_plays, gw),
        players=players,
        holdings={
            element_id: _holding_facts(rows, player, squad_gw)
            for element_id, player in players.items()
        },
        flags=[
            flag for player in players.values() for flag in _player_flags(player, gw, tough_run_fdr)
        ],
        source=FactsSource(
            bootstrap_fetched_at=max(rows.snapshots[pick.element_id].captured_at for pick in picks),
            fixtures_fetched_at=max(fixture.updated_at for fixture in rows.fixtures),
            picks_fetched_at=rows.picks_fetched_at,
        ),
    )


def _stored[Row](rows: Mapping[int, Row], key: int, missing: str) -> Row:
    row = rows.get(key)
    if row is None:
        raise IncompleteData(missing)
    return row


def chips_available(
    windows: Iterable[ChipWindow], plays: Collection[ChipPlay], gw: int
) -> list[ChipName]:
    """Chips with a window open in `gw` that were not played inside that window."""
    available = {
        window.name
        for window in windows
        if window.start_event <= gw <= window.stop_event
        and not any(
            play.name == window.name and window.start_event <= play.gameweek <= window.stop_event
            for play in plays
        )
    }
    return [name for name in ChipName if name in available]


def _player_facts(rows: StoredRows, pick: GameweekPick, gw: int) -> PlayerFacts:
    element_id = pick.element_id
    player = _stored(rows.players, element_id, f"player {element_id}")
    team = _stored(rows.teams, player.team_id, f"team {player.team_id}")
    snapshot = _stored(
        rows.snapshots, element_id, f"snapshot of player {element_id} for gameweek {gw}"
    )
    ahead = _fixture_facts(rows, team.id, gw, gw + 4)
    behind = _fixture_facts(rows, team.id, gw - 5, gw - 1)
    return PlayerFacts(
        element_id=element_id,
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
        form=snapshot.form,
        selected_by_percent=snapshot.selected_by_percent,
        ep_next=snapshot.ep_next,
        status=snapshot.status,
        chance_of_playing_next_round=snapshot.chance_of_playing_next_round,
        news=snapshot.news,
        news_added=snapshot.news_added,
        now_cost=snapshot.now_cost,
        cost_change_event=snapshot.cost_change_event,
        transfers_in_event=snapshot.transfers_in_event,
        transfers_out_event=snapshot.transfers_out_event,
        net_transfers_event=snapshot.transfers_in_event - snapshot.transfers_out_event,
        fixtures=ahead,
        fixture_counts={
            str(gameweek): sum(fixture.gameweek == gameweek for fixture in ahead)
            for gameweek in range(gw, min(gw + 4, LAST_GAMEWEEK) + 1)
        },
        next3_avg_fdr=_average(_next_three(ahead, gw)),
        next5_avg_fdr=_average(ahead),
        prev5_avg_fdr=_average(behind),
    )


def _fixture_facts(rows: StoredRows, team_id: int, first: int, last: int) -> list[FixtureFact]:
    """The team's fixtures in gameweeks `first` to `last`: by gameweek, kick-off, then id."""
    facts = []
    for row in rows.fixtures:
        if row.gameweek is None or not first <= row.gameweek <= last:
            continue
        if team_id not in (row.team_h_id, row.team_a_id):
            continue
        at_home = row.team_h_id == team_id
        opponent_id = row.team_a_id if at_home else row.team_h_id
        opponent = _stored(rows.teams, opponent_id, f"team {opponent_id}")
        facts.append(
            FixtureFact(
                fixture_id=row.id,
                gameweek=row.gameweek,
                kickoff_time=row.kickoff_time,
                opponent_team_id=opponent.id,
                opponent_short_name=opponent.short_name,
                venue="H" if at_home else "A",
                fdr=row.team_h_difficulty if at_home else row.team_a_difficulty,
            )
        )
    unscheduled = datetime.max.replace(tzinfo=UTC)
    return sorted(facts, key=lambda f: (f.gameweek, f.kickoff_time or unscheduled, f.fixture_id))


def _next_three(fixtures: Sequence[FixtureFact], gw: int) -> list[FixtureFact]:
    """Those in the first three gameweeks. They lead the list, so their indices are kept."""
    return [fixture for fixture in fixtures if fixture.gameweek <= gw + 2]


def _average(fixtures: Sequence[FixtureFact]) -> str | None:
    average = fdr_average([fixture.fdr for fixture in fixtures])
    return None if average is None else str(average)


def _holding_facts(rows: StoredRows, player: PlayerFacts, squad_gw: int) -> HoldingFacts:
    """What the manager paid for a player, and what he would sell for."""
    started_event = _started_event(rows.manager)
    # A Free Hit squad is undone after its gameweek, and its transfers with it.
    undone = {play.gameweek for play in rows.chip_plays if play.name == ChipName.freehit}
    bought = max(
        (
            transfer
            for transfer in rows.transfers
            if transfer.element_in_id == player.element_id
            and transfer.gameweek <= squad_gw
            and transfer.gameweek not in undone
        ),
        key=lambda transfer: transfer.time,
        default=None,
    )
    if bought is not None:
        source = PurchaseSource.transfer
        gameweek, cost = bought.gameweek, bought.element_in_cost
    elif started_event == 1:
        source = PurchaseSource.season_start
        start_change = rows.snapshots[player.element_id].cost_change_start
        gameweek, cost = 1, player.now_cost - start_change
    else:
        # FPL does not publish what a squad entered after gameweek 1 cost.
        source, gameweek, cost = PurchaseSource.unknown, started_event, None
    return HoldingFacts(
        element_id=player.element_id,
        purchase_source=source,
        purchase_gameweek=gameweek,
        purchase_cost=cost,
        sell_cost=None if cost is None else _sell_cost(cost, player.now_cost),
    )


def _sell_cost(purchase_cost: int, now_cost: int) -> int:
    """FPL's sell-on rule: a fall is taken whole, a rise is shared and rounded down."""
    rise = now_cost - purchase_cost
    return purchase_cost + int(rise * (1 - TRANSFERS_SELL_ON_FEE)) if rise > 0 else now_cost


# --- Flags ---

_AVAILABILITY = {
    PlayerStatus.i: FlagKind.injured,
    PlayerStatus.s: FlagKind.suspended,
    PlayerStatus.u: FlagKind.unavailable,
    PlayerStatus.n: FlagKind.unavailable,
    PlayerStatus.d: FlagKind.doubtful,
}


def _player_flags(player: PlayerFacts, gw: int, tough_run_fdr: Decimal) -> Iterator[Flag]:
    """The player's flags in `FlagKind` order. Status alone decides availability."""
    base = f"{player.web_name} ({player.team_short_name})"
    pointer = f"/players/{player.element_id}"

    if (kind := _AVAILABILITY.get(player.status)) is not None:
        chance = player.chance_of_playing_next_round
        chance_text = "" if chance is None else f", chance of playing next round {chance}%"
        news_text = f', FPL news: "{player.news}"' if player.news else ""
        yield Flag(
            kind=kind,
            element_id=player.element_id,
            reason=f"{base} is {kind} (FPL status {player.status}){chance_text}{news_text}.",
            fact_refs=[
                f"{pointer}/status",
                f"{pointer}/chance_of_playing_next_round",
                f"{pointer}/news",
            ],
        )

    if player.fixture_counts[str(gw)] == 0:
        yield Flag(
            kind=FlagKind.blank,
            element_id=player.element_id,
            reason=f"{base} has no fixture in gameweek {gw}.",
            fact_refs=[f"{pointer}/fixture_counts/{gw}"],
        )

    average = player.next3_avg_fdr
    if average is not None and Decimal(average) >= tough_run_fdr:
        count = len(_next_three(player.fixtures, gw))
        yield Flag(
            kind=FlagKind.tough_run,
            element_id=player.element_id,
            reason=f"{base} has a tough run: average FDR {average} over the next {count} fixtures "
            f"(threshold {tough_run_fdr:.2f}).",
            fact_refs=[
                f"{pointer}/next3_avg_fdr",
                *(f"{pointer}/fixtures/{index}/fdr" for index in range(count)),
            ],
        )
