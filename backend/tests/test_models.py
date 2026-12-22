"""The migrated schema on real PostgreSQL: it matches the models and enforces their constraints."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from conftest import run_alembic
from sqlalchemy import Connection, Engine, create_engine, make_url, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlmodel import Session, SQLModel, select

from app.models import (
    ChipName,
    ChipPlay,
    Gameweek,
    GameweekPick,
    IngestionRun,
    LeagueEligibility,
    LeagueEntry,
    Manager,
    ManagerTransfer,
    MiniLeague,
    NarrativeStatus,
    Player,
    Position,
    Report,
    RunKind,
    RunStatus,
    StrategyResult,
    Team,
)

NOW = datetime(2026, 11, 29, 19, 55, tzinfo=UTC)
ME = 101
LEAGUE = 7

CATALOG_QUERIES = {
    "columns": """
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
               pg_get_expr(d.adbin, d.adrelid)
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
          AND a.attnum > 0 AND NOT a.attisdropped AND c.relname <> 'alembic_version'
        ORDER BY 1, 2""",
    "constraints": """
        SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
        FROM pg_constraint
        WHERE connamespace = 'public'::regnamespace
          AND conrelid::regclass::text <> 'alembic_version'
        ORDER BY 1, 2""",
    "indexes": """
        SELECT tablename, indexname, indexdef FROM pg_indexes
        WHERE schemaname = 'public' AND tablename <> 'alembic_version'
        ORDER BY 1, 2""",
    "enums": """
        SELECT t.typname, e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid
        ORDER BY 1, e.enumsortorder""",
}


def catalog(connection: Connection) -> dict[str, list[tuple[Any, ...]]]:
    return {
        name: [tuple(row) for row in connection.execute(text(query))]
        for name, query in CATALOG_QUERIES.items()
    }


@pytest.fixture
def empty_database(shared_engine: Engine, database_url: str) -> Iterator[str]:
    """The URL of a second, empty database on the same server."""
    admin = shared_engine.execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text("CREATE DATABASE scratch"))
    yield make_url(database_url).set(database="scratch").render_as_string(hide_password=False)
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE scratch WITH (FORCE)"))


def seed_squad(session: Session) -> None:
    """The parent rows a pick, transfer, league entry or stored result points at."""
    session.add(Team(id=1, name="Team One", short_name="ONE", strength=None, updated_at=NOW))
    session.add(
        Gameweek(
            id=12,
            name="Gameweek 12",
            deadline_time=NOW,
            is_previous=False,
            is_current=True,
            is_next=False,
            finished=False,
            data_checked=False,
            updated_at=NOW,
        )
    )
    session.add(manager(ME, is_me=True))
    session.add(
        MiniLeague(
            id=LEAGUE,
            name="League",
            league_type="x",
            size=2,
            eligibility=LeagueEligibility.eligible,
            discovered_at=NOW,
        )
    )
    session.flush()
    session.add(
        Player(
            id=501,
            web_name="P01",
            first_name="P",
            second_name="01",
            team_id=1,
            position=Position.MID,
            removed=False,
            updated_at=NOW,
        )
    )
    session.commit()


def manager(manager_id: int, *, is_me: bool) -> Manager:
    return Manager(
        id=manager_id,
        entry_name=f"Entry {manager_id}",
        player_name=f"Manager {manager_id}",
        is_me=is_me,
        updated_at=NOW,
    )


def pick() -> GameweekPick:
    return GameweekPick(
        manager_id=ME,
        gameweek=12,
        element_id=501,
        position=1,
        multiplier=1,
        is_captain=False,
        is_vice_captain=False,
    )


def transfer(time: datetime = NOW) -> ManagerTransfer:
    # Elements 901 and 902 have no Player row: a transferred player may have left the game.
    return ManagerTransfer(
        manager_id=ME,
        time=time,
        gameweek=12,
        element_in_id=901,
        element_in_cost=61,
        element_out_id=902,
        element_out_cost=55,
    )


def chip_play() -> ChipPlay:
    return ChipPlay(manager_id=ME, name=ChipName.triple_captain, gameweek=12, played_at=NOW)


def league_entry() -> LeagueEntry:
    return LeagueEntry(
        league_id=LEAGUE, manager_id=ME, gameweek=12, rank=1, last_rank=2, total=700, event_total=60
    )


def report(facts_hash: str = "a" * 64) -> Report:
    return Report(
        manager_id=ME,
        gameweek=13,
        squad_as_of_gameweek=12,
        facts={"manager_id": ME},
        facts_hash=facts_hash,
        summary_status=NarrativeStatus.not_requested,
        generated_at=NOW,
    )


def strategy_result(league_id: int | None = None, facts_hash: str = "a" * 64) -> StrategyResult:
    return StrategyResult(
        manager_id=ME,
        gameweek=13,
        strategy_id="template",
        league_id=league_id,
        facts={"gameweek": 13},
        verdict={"outcome": "not_applicable"},
        facts_hash=facts_hash,
        explanation_status=NarrativeStatus.not_requested,
        generated_at=NOW,
    )


def ingestion_run() -> IngestionRun:
    return IngestionRun(kind=RunKind.reference, status=RunStatus.pending, started_at=NOW)


def assert_duplicate_rejected(session: Session, first: SQLModel, second: SQLModel) -> None:
    session.add(first)
    session.commit()
    session.expunge_all()
    session.add(second)
    with pytest.raises(IntegrityError, match="duplicate key value"):
        session.commit()


def test_autogenerate_finds_no_difference(shared_engine: Engine) -> None:
    with shared_engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, SQLModel.metadata) == []


def test_migration_builds_the_same_catalog_as_the_models(
    shared_engine: Engine, empty_database: str
) -> None:
    """Covers what autogenerate ignores: enum labels, partial indexes, NULLS NOT DISTINCT, PKs."""
    engine = create_engine(empty_database)
    SQLModel.metadata.create_all(engine)
    with engine.connect() as from_models, shared_engine.connect() as migrated:
        expected = catalog(from_models)
        assert all(expected.values())
        assert catalog(migrated) == expected
    engine.dispose()


def test_migration_can_be_undone_and_reapplied(empty_database: str) -> None:
    run_alembic(empty_database, "upgrade", "head")
    run_alembic(empty_database, "downgrade", "base")
    engine = create_engine(empty_database)
    with engine.connect() as connection:
        assert not any(catalog(connection).values())
    engine.dispose()
    run_alembic(empty_database, "upgrade", "head")


@pytest.mark.parametrize(
    "build", [pick, transfer, chip_play, league_entry, report, strategy_result]
)
def test_duplicate_key_is_rejected(session: Session, build: Any) -> None:
    """For `strategy_result` both rows have `league_id = NULL`, which must compare as equal."""
    seed_squad(session)
    assert_duplicate_rejected(session, build(), build())


def test_rows_that_differ_in_one_key_column_are_kept(session: Session) -> None:
    seed_squad(session)
    session.add_all([transfer(), transfer(NOW + timedelta(microseconds=1))])
    session.add_all([report("a" * 64), report("b" * 64)])
    session.add_all([strategy_result(), strategy_result(LEAGUE), strategy_result(None, "b" * 64)])
    session.commit()
    assert len(session.exec(select(ManagerTransfer)).all()) == 2
    assert len(session.exec(select(Report)).all()) == 2
    assert len(session.exec(select(StrategyResult)).all()) == 3


def test_only_one_manager_is_me(session: Session) -> None:
    session.add_all([manager(ME, is_me=True), manager(102, is_me=False), manager(103, is_me=False)])
    session.commit()
    session.add(manager(104, is_me=True))
    with pytest.raises(IntegrityError, match="duplicate key value"):
        session.commit()


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("player", "position"),
        ("playergameweeksnapshot", "status"),
        ("chipwindow", "name"),
        ("managergameweek", "active_chip"),
        ("chipplay", "name"),
        ("minileague", "eligibility"),
        ("ingestionrun", "kind"),
        ("ingestionrun", "status"),
        ("report", "summary_status"),
        ("strategyresult", "explanation_status"),
    ],
)
def test_unknown_enum_value_is_rejected(session: Session, table: str, column: str) -> None:
    # The value is refused while the statement is parsed, so no row is needed.
    with pytest.raises(DataError, match="invalid input value for enum"):
        session.connection().execute(text(f"UPDATE {table} SET {column} = 'bogus'"))


def test_unknown_enum_value_is_rejected_through_the_model(session: Session) -> None:
    run = ingestion_run()
    run.status = "bogus"  # pyright: ignore[reportAttributeAccessIssue]
    session.add(run)
    with pytest.raises(DataError, match="invalid input value for enum"):
        session.commit()


def test_pick_of_an_unknown_player_is_rejected(session: Session) -> None:
    seed_squad(session)
    unknown = pick()
    unknown.element_id = 999
    session.add(unknown)
    with pytest.raises(IntegrityError, match="foreign key"):
        session.commit()


def test_values_survive_a_round_trip(session: Session) -> None:
    """Times come back as the same instant, decimals exact, unset JSON as SQL NULL."""
    seed_squad(session)
    moment = datetime(2026, 11, 29, 21, 55, 0, 123456, tzinfo=timezone(timedelta(hours=2)))
    session.add(transfer(moment))
    session.add(chip_play())
    stored = report()
    stored.cost_usd = Decimal("0.0123")
    session.add(stored)
    run = ingestion_run()
    session.add(run)
    session.commit()
    session.expire_all()

    assert session.exec(select(ManagerTransfer)).one().time == moment
    assert session.exec(select(Report)).one().cost_usd == Decimal("0.0123")
    assert session.exec(select(Player)).one().position is Position.MID
    assert session.exec(select(ChipPlay)).one().name is ChipName.triple_captain
    raw = session.connection()
    assert raw.execute(text("SELECT name::text FROM chipplay")).scalar_one() == "3xc"
    assert raw.execute(text("SELECT summary IS NULL FROM report")).scalar_one() is True
    assert run.failed_entry_ids == []
    assert run.request_count == 0
