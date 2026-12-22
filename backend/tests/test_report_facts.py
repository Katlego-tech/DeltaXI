"""Squad facts, flags and holdings, checked against the worked example of the report design.

Real data: the 15 players, their market and availability values, the GW13 to GW17 fixtures (live
FPL data fetched 2026-11-29) and the season-start prices. Constructed: the picks, the ownership
history, the manager-level numbers (the hash vector's synthetic input) and the GW8 to GW12 fixture
rows, of which only each team's FDR total is real. Every variant built below is a test
construction, not FPL data.
"""

import json
from collections.abc import AsyncIterator, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, delete
from sqlmodel import Session, SQLModel, col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.config import Settings
from app.db import create_engine, open_session
from app.models import (
    ChipName,
    ChipPlay,
    ChipWindow,
    Fixture,
    Gameweek,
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
from app.numbers import fdr_average, round_half_up_2dp
from app.report.facts import (
    FactsSource,
    FixtureFact,
    Flag,
    FlagKind,
    GameweekOutOfRange,
    HoldingFacts,
    IncompleteData,
    NoSquadYet,
    PlayerFacts,
    PurchaseSource,
    SquadFacts,
    StoredRows,
    build_squad_facts,
    derive_facts,
    facts_hash,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "report"
EXAMPLE: dict[str, Any] = {
    **json.loads((FIXTURES_DIR / "squad_facts_worked_example.json").read_text("utf-8")),
    **json.loads((FIXTURES_DIR / "holdings_worked_example.json").read_text("utf-8")),
}
# Synthetic manager-level input of the design's hash vector; not a manager's data.
MANAGER_LEVEL: dict[str, Any] = {
    "manager_id": 1,
    "gameweek": 13,
    "squad_as_of_gameweek": 12,
    "squad_from_gameweek": 12,
    "bank": 5,
    "squad_value": 1000,
    "overall_rank": 100000,
    "chips_available": ["wildcard", "freehit", "bboost", "3xc"],
}
EXPECTED = {**MANAGER_LEVEL, **EXAMPLE}
EXPECTED_HASH = "5e4439f04272edd842c7f8f25644711f09aaa0d40fc3d7e23e5fe64bde97651e"

ME, GW, G = 1, 13, 12
TOUGH_RUN_FDR = Decimal("3.67")
FETCHED = datetime(2026, 11, 29, 19, 50, tzinfo=UTC)
PICKS_FETCHED = datetime(2026, 11, 29, 19, 49, 30, tzinfo=UTC)

RAYA, DE_CUYPER, VUSKOVIC, ROGERS, TAVERNIER = "1", "115", "504", "40", "68"
RICE, HAALAND, TARKOWSKI, BRANTHWAITE, JOAO_PEDRO = "13", "411", "229", "230", "165"

# The real GW13 to GW17 fixtures: id, gameweek, kick-off, home, away, home FDR, away FDR.
REAL_FIXTURES = """
125 13 2026-12-01T20:00:00Z COV IPS 2 2
124 13 2026-12-02T19:30:00Z CHE CRY 2 4
128 13 2026-12-02T19:30:00Z MCI LEE 3 5
121 13 2026-12-02T20:15:00Z AVL EVE 3 3
122 13 2026-12-02T20:15:00Z BOU BHA 4 4
123 13 2026-12-02T20:15:00Z BRE ARS 4 4
130 13 2026-12-03T20:00:00Z TOT FUL 2 3
134 14 2026-12-05T12:30:00Z CHE LIV 4 4
131 14 2026-12-05T15:00:00Z AVL CRY 2 3
132 14 2026-12-05T15:00:00Z BOU HUL 2 4
136 14 2026-12-05T15:00:00Z LEE IPS 2 3
137 14 2026-12-05T15:00:00Z MUN COV 2 3
139 14 2026-12-05T17:30:00Z NFO BHA 4 2
133 14 2026-12-05T20:00:00Z BRE MCI 4 4
135 14 2026-12-06T14:00:00Z EVE FUL 2 3
140 14 2026-12-06T16:30:00Z TOT ARS 4 3
148 15 2026-12-12T15:00:00Z LIV LEE 3 4
149 15 2026-12-12T17:30:00Z MCI CHE 4 5
141 15 2026-12-13T14:00:00Z ARS BOU 3 5
142 15 2026-12-13T14:00:00Z BHA EVE 3 4
143 15 2026-12-13T16:30:00Z COV AVL 3 2
146 15 2026-12-14T20:00:00Z HUL TOT 3 2
152 16 2026-12-19T15:00:00Z BOU COV 2 4
156 16 2026-12-19T15:00:00Z LEE FUL 2 3
158 16 2026-12-19T15:00:00Z MCI HUL 2 5
157 16 2026-12-19T17:30:00Z LIV TOT 3 4
154 16 2026-12-20T14:00:00Z BHA IPS 2 4
159 16 2026-12-20T14:00:00Z NFO EVE 3 2
151 16 2026-12-20T16:30:00Z ARS MUN 3 5
155 16 2026-12-21T20:00:00Z CHE AVL 3 4
161 17 2026-12-26T12:30:00Z AVL LEE 3 3
164 17 2026-12-26T15:00:00Z EVE SUN 2 3
165 17 2026-12-26T15:00:00Z FUL BHA 4 3
170 17 2026-12-26T15:00:00Z TOT BOU 3 3
169 17 2026-12-26T20:00:00Z NEW MCI 4 3
162 17 2026-12-27T14:00:00Z COV CHE 4 2
163 17 2026-12-27T19:00:00Z CRY ARS 4 2
"""


def fixture_row(fixture_id: int, gameweek: int | None, **columns: Any) -> Fixture:
    values = {"started": False, "finished": False, "updated_at": FETCHED, **columns}
    return Fixture(id=fixture_id, gameweek=gameweek, **values)


def previous_fixtures() -> Iterator[Fixture]:
    """Constructed GW8 to GW12 rows. The pairings are ours; each team's FDR total is the real one.

    A round robin over the squad's ten teams gives every team one fixture per gameweek. A team's
    total is its published five-fixture average times five, spread as evenly as whole numbers allow.
    """
    totals = {
        player["team_id"]: int(Decimal(player["prev5_avg_fdr"]) * 5)
        for player in EXAMPLE["players"].values()
    }
    fixed, *circle = sorted(totals)
    for week in range(5):
        fdr = {team: total // 5 + (week < total % 5) for team, total in totals.items()}
        order = [fixed, *circle[week:], *circle[:week]]
        for pair in range(5):
            home, away = order[pair], order[-1 - pair]
            yield fixture_row(
                9001 + week * 5 + pair,
                8 + week,
                team_h_id=home,
                team_a_id=away,
                team_h_difficulty=fdr[home],
                team_a_difficulty=fdr[away],
                started=True,
                finished=True,
            )


def worked_rows() -> StoredRows:
    """The stored rows behind the worked example, new objects on every call."""
    numbers = gameweek_row(G, overall_rank=100000, bank=5, value=1000)
    facts = EXAMPLE["players"].values()
    names = {f["opponent_team_id"]: f["opponent_short_name"] for p in facts for f in p["fixtures"]}
    # The design names only the squad's teams in full. No fact reads another team's name.
    full_names = names | {p["team_id"]: p["team_name"] for p in facts}
    names |= {p["team_id"]: p["team_short_name"] for p in facts}
    team_ids = {short_name: team_id for team_id, short_name in names.items()}
    fixtures = list(previous_fixtures())
    for line in REAL_FIXTURES.split("\n")[1:-1]:
        fixture_id, gameweek, kickoff, home, away, home_fdr, away_fdr = line.split()
        fixtures.append(
            fixture_row(
                int(fixture_id),
                int(gameweek),
                kickoff_time=datetime.fromisoformat(kickoff),
                team_h_id=team_ids[home],
                team_a_id=team_ids[away],
                team_h_difficulty=int(home_fdr),
                team_a_difficulty=int(away_fdr),
            )
        )
    return StoredRows(
        manager=Manager(
            id=ME,
            entry_name="Constructed entry",
            player_name="Constructed manager",
            is_me=True,
            started_event=1,
            updated_at=FETCHED,
        ),
        manager_gameweek=numbers,
        squad_gameweek=numbers,
        picks=[
            GameweekPick(
                manager_id=ME,
                gameweek=G,
                element_id=p["element_id"],
                position=p["squad_slot"],
                multiplier=p["multiplier"],
                is_captain=p["is_captain"],
                is_vice_captain=p["is_vice_captain"],
            )
            for p in facts
        ],
        players={
            p["element_id"]: Player(
                id=p["element_id"],
                web_name=p["web_name"],
                first_name=p["first_name"],
                second_name=p["second_name"],
                team_id=p["team_id"],
                position=Position[p["position"]],
                removed=False,
                updated_at=FETCHED,
            )
            for p in facts
        },
        teams={
            team_id: Team(
                id=team_id, name=full_names[team_id], short_name=short_name, updated_at=FETCHED
            )
            for team_id, short_name in names.items()
        },
        snapshots={p["element_id"]: snapshot_row(p) for p in facts},
        fixtures=fixtures,
        # The real windows that contain gameweek 13, and wildcard's second one.
        chip_windows=[
            ChipWindow(id=1, name=ChipName.wildcard, number=1, start_event=2, stop_event=19),
            ChipWindow(id=2, name=ChipName.wildcard, number=1, start_event=20, stop_event=38),
            ChipWindow(id=3, name=ChipName.freehit, number=1, start_event=2, stop_event=19),
            ChipWindow(id=4, name=ChipName.bboost, number=1, start_event=1, stop_event=19),
            ChipWindow(id=5, name=ChipName.triple_captain, number=1, start_event=1, stop_event=19),
        ],
        chip_plays=[],
        transfers=[],
        picks_fetched_at=PICKS_FETCHED,
    )


def gameweek_row(gameweek: int, *, overall_rank: int, bank: int, value: int) -> ManagerGameweek:
    return ManagerGameweek(
        manager_id=ME,
        gameweek=gameweek,
        overall_rank=overall_rank,
        bank=bank,
        value=value,
        # Required columns no fact reads.
        points=0,
        total_points=0,
        event_transfers=0,
        event_transfers_cost=0,
        points_on_bench=0,
    )


def snapshot_row(player: Mapping[str, Any]) -> PlayerGameweekSnapshot:
    holding = EXAMPLE["holdings"][str(player["element_id"])]
    news_added = player["news_added"]
    return PlayerGameweekSnapshot(
        player_id=player["element_id"],
        gameweek=GW,
        now_cost=player["now_cost"],
        cost_change_event=player["cost_change_event"],
        cost_change_start=player["now_cost"] - holding["purchase_cost"],
        form=Decimal(player["form"]),
        selected_by_percent=Decimal(player["selected_by_percent"]),
        ep_next=Decimal(player["ep_next"]),
        status=PlayerStatus(player["status"]),
        chance_of_playing_next_round=player["chance_of_playing_next_round"],
        news=player["news"],
        news_added=news_added and datetime.fromisoformat(news_added),
        transfers_in_event=player["transfers_in_event"],
        transfers_out_event=player["transfers_out_event"],
        captured_at=FETCHED,
        # Required columns no fact reads.
        points_per_game=Decimal("0.0"),
        total_points=0,
        minutes=0,
    )


def derive(rows: StoredRows, gw: int = GW, tough_run_fdr: Decimal = TOUGH_RUN_FDR) -> SquadFacts:
    return derive_facts(rows, gw, tough_run_fdr=tough_run_fdr)


def dump(facts: SquadFacts) -> dict[str, Any]:
    return facts.model_dump(mode="json", exclude={"source"})


def without_fixtures(*fixture_ids: int) -> StoredRows:
    """The worked rows with fixtures removed: modified test data, not FPL data."""
    rows = worked_rows()
    rows.fixtures[:] = [row for row in rows.fixtures if row.id not in fixture_ids]
    return rows


def moved_to(rows: StoredRows, gw: int) -> StoredRows:
    """The rows with the whole schedule shifted so that the GW13 fixtures fall in `gw`."""
    for row in rows.fixtures:
        assert row.gameweek is not None
        row.gameweek += gw - GW
    rows.fixtures[:] = [row for row in rows.fixtures if row.gameweek and 1 <= row.gameweek <= 38]
    return rows


def flag_keys(facts: SquadFacts) -> list[tuple[str, int]]:
    return [(flag.kind.value, flag.element_id) for flag in facts.flags]


# --- The worked example, from the database ---


def store(session: Session, rows: StoredRows) -> None:
    """Write the rows and their parents, in foreign-key order."""
    groups: list[list[SQLModel]] = [
        [
            *rows.teams.values(),
            *rows.chip_windows,
            rows.manager,
            *(
                # Only the id matters: the report gameweek is an argument.
                Gameweek(
                    id=number,
                    name=f"Gameweek {number}",
                    deadline_time=FETCHED,
                    is_previous=False,
                    is_current=number == G,
                    is_next=number == GW,
                    finished=number < G,
                    data_checked=number < G,
                    updated_at=FETCHED,
                )
                for number in range(1, 39)
            ),
        ],
        [*rows.players.values(), *rows.fixtures, rows.manager_gameweek],
        [*rows.picks, *rows.snapshots.values(), *rows.chip_plays, *rows.transfers],
        [entry_run(finished_at=rows.picks_fetched_at)],
    ]
    for group in groups:
        session.add_all(group)
        session.flush()
    session.commit()


def entry_run(**columns: Any) -> IngestionRun:
    values = {
        "kind": RunKind.entry,
        "target_id": ME,
        "gameweek": G,
        "status": RunStatus.complete,
        "started_at": PICKS_FETCHED - timedelta(seconds=5),
        **columns,
    }
    return IngestionRun(**values)


@pytest.fixture
async def reader(engine: Engine, database_url: str) -> AsyncIterator[AsyncSession]:
    """The async session the app reads with, on the emptied test database."""
    async_engine = create_engine(database_url)
    async with open_session(async_engine) as session:
        yield session
    await async_engine.dispose()


async def build(reader: AsyncSession, gw: int = GW) -> SquadFacts:
    return await build_squad_facts(reader, ME, gw, tough_run_fdr=TOUGH_RUN_FDR)


async def test_worked_example_is_reproduced(session: Session, reader: AsyncSession) -> None:
    store(session, worked_rows())
    facts = await build(reader)
    assert dump(facts) == EXPECTED
    assert facts_hash(facts) == EXPECTED_HASH
    assert facts.source == FactsSource(
        bootstrap_fetched_at=FETCHED,
        fixtures_fetched_at=FETCHED,
        picks_fetched_at=PICKS_FETCHED,
    )
    assert facts.model_dump(mode="json")["source"]["picks_fetched_at"] == "2026-11-29T19:49:30Z"
    assert not reader.new and not reader.dirty


async def test_rows_of_other_managers_and_gameweeks_are_not_read(
    session: Session, reader: AsyncSession
) -> None:
    store(session, worked_rows())
    other = 2
    later = FETCHED + timedelta(days=1)
    session.add(
        Manager(id=other, entry_name="Other", player_name="Other", is_me=False, updated_at=later)
    )
    session.flush()
    haaland = snapshot_row(EXAMPLE["players"][HAALAND])
    haaland.gameweek, haaland.now_cost, haaland.captured_at = G, 1, later
    session.add_all(
        [
            haaland,
            GameweekPick(
                manager_id=ME,
                gameweek=G - 1,
                element_id=411,
                position=1,
                multiplier=1,
                is_captain=False,
                is_vice_captain=False,
            ),
            # The same gameweek as the squad's picks, two of the same players.
            *(
                GameweekPick(
                    manager_id=other,
                    gameweek=G,
                    element_id=element_id,
                    position=position,
                    multiplier=1,
                    is_captain=False,
                    is_vice_captain=False,
                )
                for position, element_id in enumerate((411, 1), start=1)
            ),
            ChipPlay(manager_id=other, name=ChipName.bboost, gameweek=5, played_at=later),
            transfer(411, 9, 150, manager_id=other),
            # A postponed fixture has no gameweek and is ignored.
            fixture_row(
                9900,
                None,
                team_h_id=1,
                team_a_id=5,
                team_h_difficulty=5,
                team_a_difficulty=5,
                updated_at=later,
            ),
            entry_run(target_id=other, started_at=later, finished_at=later),
            entry_run(gameweek=G - 1, started_at=later, finished_at=later),
            entry_run(status=RunStatus.failed, started_at=later, finished_at=later),
            entry_run(kind=RunKind.league, started_at=later, finished_at=later),
        ]
    )
    session.commit()
    facts = await build(reader)
    assert dump(facts) == EXPECTED
    assert facts.source.model_dump() == {
        "bootstrap_fetched_at": FETCHED,
        "fixtures_fetched_at": FETCHED,
        "picks_fetched_at": PICKS_FETCHED,
    }


async def test_stored_transfers_and_chips_reach_the_facts(
    session: Session, reader: AsyncSession
) -> None:
    rows = worked_rows()
    rows.transfers.append(transfer(411, 9, 150))
    rows.chip_plays.append(chip_play(ChipName.bboost, 7))
    store(session, rows)
    facts = await build(reader)
    assert dump(facts)["holdings"][HAALAND] == {
        "element_id": 411,
        "purchase_source": "transfer",
        "purchase_gameweek": 9,
        "purchase_cost": 150,
        "sell_cost": 153,
    }
    assert dump(facts)["chips_available"] == ["wildcard", "freehit", "3xc"]


async def test_source_is_the_newest_of_the_rows_read(
    session: Session, reader: AsyncSession
) -> None:
    rows = worked_rows()
    newest = FETCHED + timedelta(hours=1)
    rows.snapshots[68].captured_at = newest
    rows.fixtures[3].updated_at = newest + timedelta(minutes=1)
    store(session, rows)
    newer_run = PICKS_FETCHED + timedelta(hours=2)
    session.add(entry_run(started_at=newer_run, finished_at=newer_run))
    session.commit()
    facts = await build(reader)
    assert facts.source.bootstrap_fetched_at == newest
    assert facts.source.fixtures_fetched_at == newest + timedelta(minutes=1)
    assert facts.source.picks_fetched_at == newer_run
    assert facts_hash(facts) == EXPECTED_HASH


# --- After a Free Hit ---

S = G - 1
ALYSSON, ISAK = 52, 379


def play_free_hit(session: Session) -> None:
    """The stored squad becomes that of GW11, and another one is fielded in GW12 on a Free Hit.

    Constructed, not a manager's data: Isak is in for Alysson, Raya is captain instead of Haaland,
    and Haaland was bought again that week. Every player is real.
    """
    numbers = session.get_one(ManagerGameweek, (ME, G))
    session.add(gameweek_row(S, overall_rank=200000, bank=numbers.bank, value=numbers.value))
    numbers.bank, numbers.value, numbers.active_chip = 31, 1012, ChipName.freehit
    if session.get(Player, ISAK) is None:
        liverpool = session.exec(select(Team).where(Team.short_name == "LIV")).one()
        session.add(
            Player(
                id=ISAK,
                web_name="Isak",
                first_name="",
                second_name="",
                team_id=liverpool.id,
                position=Position.FWD,
                removed=False,
                updated_at=FETCHED,
            )
        )
    mine = select(GameweekPick).where(GameweekPick.manager_id == ME, GameweekPick.gameweek == G)
    picks = session.exec(mine).all()
    fielded = [
        GameweekPick(
            manager_id=ME,
            gameweek=G,
            element_id=ISAK if pick.element_id == ALYSSON else pick.element_id,
            position=pick.position,
            multiplier=2 if pick.element_id == int(RAYA) else min(pick.multiplier, 1),
            is_captain=pick.element_id == int(RAYA),
            is_vice_captain=pick.is_vice_captain,
        )
        for pick in picks
    ]
    for pick in picks:
        pick.gameweek = S
    session.flush()
    session.add_all([*fielded, chip_play(ChipName.freehit, G), transfer(int(HAALAND), G, 150)])
    session.commit()


AFTER_FREE_HIT = {
    **EXPECTED,
    "squad_from_gameweek": S,
    "chips_available": ["wildcard", "bboost", "3xc"],
}


async def test_after_a_free_hit_the_facts_are_about_the_squad_given_back(
    session: Session, reader: AsyncSession
) -> None:
    """The players, captain, bank, value and purchases are those of GW11; the rank is GW12's."""
    store(session, worked_rows())
    play_free_hit(session)
    facts = await build(reader)
    assert dump(facts) == AFTER_FREE_HIT
    assert (facts.overall_rank, facts.source.picks_fetched_at) == (100000, PICKS_FETCHED)


async def test_an_old_free_hit_changes_only_the_chips(
    session: Session, reader: AsyncSession
) -> None:
    rows = worked_rows()
    rows.chip_plays.append(chip_play(ChipName.freehit, 5))
    store(session, rows)
    assert dump(await build(reader)) == {**AFTER_FREE_HIT, "squad_from_gameweek": G}


async def test_the_squad_given_back_must_be_stored(session: Session, reader: AsyncSession) -> None:
    store(session, worked_rows())
    play_free_hit(session)
    session.execute(delete(GameweekPick).where(col(GameweekPick.gameweek) == S))
    session.commit()
    with pytest.raises(NoSquadYet, match="no picks for manager 1 in gameweek 11"):
        await build(reader)


@pytest.mark.parametrize("gameweek", [S, G])
async def test_the_numbers_of_both_gameweeks_must_be_stored(
    session: Session, reader: AsyncSession, gameweek: int
) -> None:
    store(session, worked_rows())
    play_free_hit(session)
    session.execute(delete(ManagerGameweek).where(col(ManagerGameweek.gameweek) == gameweek))
    session.commit()
    with pytest.raises(IncompleteData, match=f"manager 1 in gameweek {gameweek}"):
        await build(reader)


async def test_a_free_hit_in_the_first_gameweek_leaves_no_squad(
    session: Session, reader: AsyncSession
) -> None:
    """Constructed: FPL does not allow it."""
    rows = worked_rows()
    rows.manager.started_event = G
    store(session, rows)
    play_free_hit(session)
    with pytest.raises(NoSquadYet):
        await build(reader)


# --- Failure paths ---


@pytest.mark.parametrize("gw", [0, 39])
async def test_gameweek_out_of_range(reader: AsyncSession, gw: int) -> None:
    with pytest.raises(GameweekOutOfRange):
        await build(reader, gw)
    assert issubclass(GameweekOutOfRange, ValueError)


@pytest.mark.parametrize("gw", [1, 13])
async def test_no_picks_means_no_squad_yet(reader: AsyncSession, gw: int) -> None:
    with pytest.raises(NoSquadYet):
        await build(reader, gw)


async def test_an_entry_run_must_have_completed(session: Session, reader: AsyncSession) -> None:
    store(session, worked_rows())
    run = session.exec(select(IngestionRun)).one()
    run.status = RunStatus.partial
    session.commit()
    with pytest.raises(IncompleteData, match="entry run"):
        await build(reader)


async def test_the_manager_gameweek_row_must_exist(session: Session, reader: AsyncSession) -> None:
    store(session, worked_rows())
    session.execute(delete(ManagerGameweek))
    session.commit()
    with pytest.raises(IncompleteData, match="manager 1 in gameweek 12"):
        await build(reader)


async def test_a_missing_snapshot_is_incomplete(session: Session, reader: AsyncSession) -> None:
    store(session, worked_rows())
    session.execute(
        delete(PlayerGameweekSnapshot).where(col(PlayerGameweekSnapshot.player_id) == 13)
    )
    session.commit()
    with pytest.raises(IncompleteData, match="player 13") as raised:
        await build(reader)
    assert raised.value.missing == "snapshot of player 13 for gameweek 13"


async def test_an_empty_schedule_is_not_a_blank(session: Session, reader: AsyncSession) -> None:
    store(session, worked_rows())
    session.execute(delete(Fixture).where(col(Fixture.gameweek) == GW))
    session.commit()
    with pytest.raises(IncompleteData, match="fixtures of gameweek 13"):
        await build(reader)


def test_missing_rows_are_named() -> None:
    rows = worked_rows()
    del rows.players[13]
    with pytest.raises(IncompleteData, match="player 13"):
        derive(rows)

    rows = worked_rows()
    del rows.teams[15]
    with pytest.raises(IncompleteData, match="team 15"):
        derive(rows)

    rows = worked_rows()
    del rows.teams[8]  # an opponent only
    with pytest.raises(IncompleteData, match="team 8"):
        derive(rows)

    rows = worked_rows()
    rows.picks.pop()
    with pytest.raises(IncompleteData, match="15 picks"):
        derive(rows)

    rows = worked_rows()
    rows.manager.started_event = None
    with pytest.raises(IncompleteData, match="started_event"):
        derive(rows)


# --- Facts ---


def test_nulls_stay_null() -> None:
    rows = worked_rows()
    rows.manager_gameweek.overall_rank = None
    rows.snapshots[1].ep_next = None
    facts = dump(derive(rows))
    assert facts["overall_rank"] is None
    assert facts["players"][RAYA]["ep_next"] is None
    assert facts["players"][DE_CUYPER]["chance_of_playing_next_round"] is None
    assert facts["players"][DE_CUYPER]["news_added"] is None


def test_chips_available_follow_their_windows() -> None:
    rows = worked_rows()
    rows.chip_plays[:] = [
        chip_play(ChipName.wildcard, 19),  # the last gameweek of the window
        chip_play(ChipName.triple_captain, 1),  # the first
        chip_play(ChipName.freehit, 20),  # outside it
    ]
    assert derive(rows).chips_available == [ChipName.freehit, ChipName.bboost]

    # Wildcard's second window, 20 to 38, is a new chip.
    late = moved_to(rows, 20)
    assert derive(late, 20).chips_available == [ChipName.wildcard]


def test_a_double_gameweek_is_a_fact_and_not_a_flag() -> None:
    """Constructed: Raya's GW14 fixture moved into GW13, without a kick-off time."""
    rows = worked_rows()
    moved = next(row for row in rows.fixtures if row.id == 140)
    moved.gameweek, moved.kickoff_time = 13, None
    facts = derive(rows)
    raya = facts.players[RAYA]
    assert [f.fixture_id for f in raya.fixtures] == [123, 140, 141, 151, 163]
    assert raya.fixture_counts == {"13": 2, "14": 0, "15": 1, "16": 1, "17": 1}
    assert raya.next3_avg_fdr == "3.33"
    assert flag_keys(facts) == flag_keys(derive(worked_rows()))


def test_fixtures_are_ordered_by_gameweek_kickoff_and_id() -> None:
    rows = worked_rows()
    by_id = {row.id: row for row in rows.fixtures}
    for fixture_id in (151, 163, 141):
        by_id[fixture_id].gameweek = 14
    by_id[163].kickoff_time = by_id[151].kickoff_time = by_id[140].kickoff_time
    by_id[140].kickoff_time = None
    rows.fixtures.reverse()
    order = [f.fixture_id for f in derive(rows).players[RAYA].fixtures]
    assert order == [123, 151, 163, 141, 140]


def test_windows_stop_at_the_ends_of_the_season() -> None:
    last = derive(moved_to(worked_rows(), 38), 38).players[RAYA]
    assert last.fixture_counts == {"38": 1}
    assert (last.next3_avg_fdr, last.next5_avg_fdr) == ("4.00", "4.00")

    second = derive(moved_to(worked_rows(), 2), 2).players[RAYA]
    # Only GW1 is behind it. Its FDR is the constructed row's: 16 over five is 4, 3, 3, 3, 3.
    assert second.prev5_avg_fdr == "3.00"


def test_fixtures_just_outside_the_windows_are_ignored() -> None:
    """Constructed rows for Raya's team, one gameweek beyond each end, with extreme difficulties."""
    rows = worked_rows()
    for fixture_id, gameweek in ((9901, G - 5), (9902, GW + 5)):
        difficulty = {"team_h_difficulty": 5, "team_a_difficulty": 5}
        rows.fixtures.append(
            fixture_row(fixture_id, gameweek, team_h_id=1, team_a_id=5, **difficulty)
        )
    assert dump(derive(rows)) == EXPECTED


def test_no_previous_fixtures_give_a_null_average() -> None:
    rows = worked_rows()
    rows.fixtures[:] = [row for row in rows.fixtures if row.id < 9000]
    assert derive(rows).players[RAYA].prev5_avg_fdr is None


# --- Flags, either side of each boundary ---


@pytest.mark.parametrize(
    ("kind", "flagged", "not_flagged"),
    [
        ("injured", JOAO_PEDRO, HAALAND),
        ("suspended", TARKOWSKI, BRANTHWAITE),
        ("doubtful", RICE, DE_CUYPER),
        ("doubtful", VUSKOVIC, DE_CUYPER),
        ("tough_run", ROGERS, RAYA),
    ],
)
def test_real_rows_either_side_of_a_flag(kind: str, flagged: str, not_flagged: str) -> None:
    keys = flag_keys(derive(worked_rows()))
    assert (kind, int(flagged)) in keys
    assert (kind, int(not_flagged)) not in keys


@pytest.mark.parametrize(
    ("status", "news"),
    [
        ("u", "Has joined Al Hilal permanently"),
        ("n", "Ineligible to face parent club - Expected back 5 Dec"),
    ],
)
def test_unavailable(status: str, news: str) -> None:
    """The real availability of two players outside the squad, put on Raya's row."""
    rows = worked_rows()
    assert (FlagKind.unavailable.value, 1) not in flag_keys(derive(rows))
    snapshot = rows.snapshots[1]
    snapshot.status = PlayerStatus(status)
    snapshot.chance_of_playing_next_round, snapshot.news = 0, news
    assert derive(rows).flags[0] == Flag(
        kind=FlagKind.unavailable,
        element_id=1,
        reason=f"Raya (ARS) is unavailable (FPL status {status}), "
        f'chance of playing next round 0%, FPL news: "{news}".',
        fact_refs=[
            "/players/1/status",
            "/players/1/chance_of_playing_next_round",
            "/players/1/news",
        ],
    )


def test_status_alone_decides_availability() -> None:
    rows = worked_rows()
    rows.snapshots[1].chance_of_playing_next_round = 0
    rows.snapshots[1].news = "Suspended until 13 Dec"
    rows.snapshots[504].chance_of_playing_next_round = None
    rows.snapshots[504].news = ""
    flags = derive(rows).flags
    assert [flag.element_id for flag in flags if flag.element_id == 1] == []
    assert flags[0].reason == "Vuskovic (BHA) is doubtful (FPL status d)."


def test_blank_on_a_derived_copy_of_the_schedule() -> None:
    facts = derive(without_fixtures(123))
    raya = facts.players[RAYA]
    assert raya.fixture_counts == {"13": 0, "14": 1, "15": 1, "16": 1, "17": 1}
    assert [f.fdr for f in raya.fixtures] == [3, 3, 3, 2]
    assert (raya.next3_avg_fdr, raya.next5_avg_fdr) == ("3.00", "2.75")
    assert raya.prev5_avg_fdr == "3.20"
    assert flag_keys(facts) == [
        ("blank", 1),
        ("doubtful", 504),
        ("tough_run", 40),
        ("tough_run", 68),
        ("doubtful", 13),
        ("blank", 13),
        ("tough_run", 411),
        ("suspended", 229),
        ("tough_run", 346),
        ("injured", 165),
        ("tough_run", 165),
    ]
    assert facts.flags[0].reason == "Raya (ARS) has no fixture in gameweek 13."
    assert facts.flags[0].fact_refs == ["/players/1/fixture_counts/13"]
    assert facts.flags[5].reason == "Rice (ARS) has no fixture in gameweek 13."
    # Every flag of the unmodified data is still there, unchanged.
    assert [f for f in facts.flags if f.kind != "blank"] == derive(worked_rows()).flags


def test_three_blanks_give_a_null_average_and_no_tough_run() -> None:
    facts = derive(without_fixtures(123, 140, 141))
    raya = facts.players[RAYA]
    assert list(raya.fixture_counts.values()) == [0, 0, 0, 1, 1]
    assert (raya.next3_avg_fdr, raya.next5_avg_fdr) == (None, "2.50")
    assert [kind for kind, element in flag_keys(facts) if element == 1] == ["blank"]
    assert facts.players[TAVERNIER].next3_avg_fdr == "3.00"
    assert ("tough_run", 68) not in flag_keys(facts)


def test_a_later_blank_is_not_flagged() -> None:
    facts = derive(without_fixtures(140))
    assert facts.players[RAYA].fixture_counts["14"] == 0
    assert "blank" not in {flag.kind.value for flag in facts.flags}


def test_tough_run_uses_the_setting_and_counts_the_fixtures_that_exist() -> None:
    facts = derive(without_fixtures(123), tough_run_fdr=Decimal("3.0"))
    raya = next(f for f in facts.flags if f.element_id == 1 and f.kind == FlagKind.tough_run)
    assert raya.reason == (
        "Raya (ARS) has a tough run: average FDR 3.00 over the next 2 fixtures (threshold 3.00)."
    )
    assert raya.fact_refs == [
        "/players/1/next3_avg_fdr",
        "/players/1/fixtures/0/fdr",
        "/players/1/fixtures/1/fdr",
    ]
    assert "tough_run" not in dict(flag_keys(derive(worked_rows(), tough_run_fdr=Decimal("3.68"))))


def test_the_threshold_setting_is_an_exact_decimal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DELTAXI_TOUGH_RUN_FDR", raising=False)
    assert Settings().tough_run_fdr == Decimal("3.67")
    monkeypatch.setenv("DELTAXI_TOUGH_RUN_FDR", "3.33")
    assert Settings().tough_run_fdr == Decimal("3.33")


# --- Holdings ---


def chip_play(name: ChipName, gameweek: int) -> ChipPlay:
    return ChipPlay(manager_id=ME, name=name, gameweek=gameweek, played_at=FETCHED)


def transfer(element: int, gameweek: int, cost: int, manager_id: int = ME) -> ManagerTransfer:
    """A transfer in. What went out is not read; its columns repeat the player who came in."""
    return ManagerTransfer(
        manager_id=manager_id,
        time=datetime(2026, 8, 20, tzinfo=UTC) + timedelta(weeks=gameweek),
        gameweek=gameweek,
        element_in_id=element,
        element_in_cost=cost,
        element_out_id=element,
        element_out_cost=cost,
    )


def raya_holding(
    gw: int,
    transfers: list[tuple[int, int]],
    *,
    now_cost: int | None = None,
    free_hit: int | None = None,
    started_event: int = 1,
) -> tuple[PurchaseSource, int, int | None, int | None]:
    """Raya's holding in the report for `gw`; he stands in for the player whose rows these are."""
    rows = moved_to(worked_rows(), gw)
    rows.manager.started_event = started_event
    rows.transfers[:] = [transfer(1, gameweek, cost) for gameweek, cost in transfers]
    if now_cost is not None:
        rows.snapshots[1].now_cost = now_cost
    if free_hit is not None:
        rows.chip_plays.append(chip_play(ChipName.freehit, free_hit))
    holding = derive(rows, gw).holdings[RAYA]
    return (
        holding.purchase_source,
        holding.purchase_gameweek,
        holding.purchase_cost,
        holding.sell_cost,
    )


@pytest.mark.parametrize(
    ("transfers", "now_cost", "gameweek", "cost", "sell_cost"),
    [
        pytest.param([(3, 55)], 64, 3, 55, 59, id="124-odd-rise"),
        pytest.param([(3, 155)], 159, 3, 155, 157, id="411-even-rise"),
        pytest.param([(9, 50)], 53, 9, 50, 51, id="566-rise-of-3"),
        pytest.param([(10, 62)], 62, 10, 62, 62, id="1-no-change"),
        pytest.param([(3, 40)], 39, 3, 40, 39, id="302-fall"),
        pytest.param([(12, 52), (5, 50)], 54, 12, 52, 53, id="334-latest-wins"),
    ],
)
def test_purchase_and_sale_price_of_real_gw16_holdings(
    transfers: list[tuple[int, int]], now_cost: int, gameweek: int, cost: int, sell_cost: int
) -> None:
    holding = raya_holding(17, transfers, now_cost=now_cost, free_hit=5)
    assert holding == (PurchaseSource.transfer, gameweek, cost, sell_cost)


def test_latest_transfer_wins_without_a_free_hit() -> None:
    assert raya_holding(17, [(12, 52), (3, 50)], now_cost=54)[1:3] == (12, 52)


@pytest.mark.parametrize("newest_first", [False, True])
def test_the_later_of_two_buys_in_one_gameweek_wins(newest_first: bool) -> None:
    """Constructed rows: bought, sold and bought back in the same gameweek, a little cheaper."""
    first, second = transfer(1, 9, 61), transfer(1, 9, 58)
    second.time += timedelta(hours=1)
    rows = worked_rows()
    rows.transfers.extend([second, first] if newest_first else [first, second])
    holding = derive(rows).holdings[RAYA]
    assert (holding.purchase_gameweek, holding.purchase_cost, holding.sell_cost) == (9, 58, 60)


def test_free_hit_transfers_never_count() -> None:
    """Constructed rows. For GW6 the squad is that of GW4, which FPL has given back."""
    transfers = [(3, 50), (5, 54)]
    assert raya_holding(9, transfers, free_hit=5)[:3] == (PurchaseSource.transfer, 3, 50)
    assert raya_holding(6, transfers, free_hit=5)[:3] == (PurchaseSource.transfer, 3, 50)


def test_a_transfer_for_the_report_gameweek_is_ignored() -> None:
    """Constructed rows. Raya's season-start price is 60 and he now costs 62."""
    assert raya_holding(9, [(9, 61)]) == (PurchaseSource.season_start, 1, 60, 61)


def test_an_unknown_purchase_has_no_price() -> None:
    """Constructed rows: the first squad was entered after gameweek 1."""
    assert raya_holding(9, [], started_event=2) == (PurchaseSource.unknown, 2, None, None)


def test_a_late_starter_still_knows_transferred_prices() -> None:
    holding = raya_holding(9, [(4, 58)], started_event=2)
    assert holding == (PurchaseSource.transfer, 4, 58, 60)


# --- The hash and the shape ---


def test_hash_vectors() -> None:
    assert facts_hash(derive(worked_rows())) == EXPECTED_HASH

    news = worked_rows()
    news.snapshots[504].news = "Ankle injury - 50% chance of playing"
    changed = dump(derive(news))
    # The vector changes the news alone; a real build also quotes it in the flag's reason.
    changed["flags"] = EXAMPLE["flags"]
    assert (
        facts_hash(SquadFacts.model_validate({**changed, "source": source_json()}))
        == "ed6987fa20c9c15200fdb5071e37460965908855c94b135ec22fe727b63c3035"
    )
    assert facts_hash(derive(news)) != EXPECTED_HASH

    bought = worked_rows()
    bought.transfers.append(transfer(411, 9, 150))
    assert (
        facts_hash(derive(bought))
        == "6899f0a1f1e3f397a6857d39104285793ad54f138caf47eaa777a7c5de6de456"
    )


def source_json() -> dict[str, str]:
    return dict.fromkeys(FactsSource.model_fields, "2026-11-29T19:50:00Z")


def test_hash_changes_when_a_flag_appears_or_disappears() -> None:
    lower, higher = Decimal("3.33"), Decimal("4")
    hashes = {facts_hash(derive(worked_rows(), tough_run_fdr=x)) for x in (lower, higher)}
    assert len(hashes | {EXPECTED_HASH}) == 3


def test_stored_json_reads_back_as_the_same_facts() -> None:
    facts = derive(worked_rows())
    assert SquadFacts.model_validate(facts.model_dump(mode="json")) == facts
    assert SquadFacts.model_validate_json(facts.model_dump_json()) == facts


def test_models_are_closed_and_have_no_free_transfer_field() -> None:
    models: tuple[type[BaseModel], ...] = (
        SquadFacts,
        PlayerFacts,
        FixtureFact,
        Flag,
        HoldingFacts,
        FactsSource,
    )
    for model in models:
        assert model.model_config.get("extra") == "forbid"
        assert model.model_config.get("frozen") is True
        for name in model.model_fields:
            assert "free" not in name and "transfers_available" not in name
    with pytest.raises(ValidationError):
        SquadFacts.model_validate({**EXPECTED, "source": source_json(), "free_transfers": 1})


# --- Shared numbers ---


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [(11, 3, "3.67"), (10, 3, "3.33"), (25, 8, "3.13"), (-25, 8, "-3.13"), (0, 5, "0.00")],
)
def test_round_half_up_2dp(numerator: int, denominator: int, expected: str) -> None:
    assert str(round_half_up_2dp(numerator, denominator)) == expected


def test_fdr_average() -> None:
    assert str(fdr_average([2, 4, 5])) == "3.67"
    assert fdr_average([]) is None
