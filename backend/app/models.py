"""The domain model: every persisted entity and enumeration.

IDs of FPL objects are FPL's own integers. Money is integer tenths of £m, as FPL sends it.
Every timestamp is a UTC `timestamptz`.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from typing import Any

from sqlalchemy import JSON, DateTime, Index, Numeric, UniqueConstraint, text
from sqlalchemy import Enum as EnumType
from sqlmodel import Field, SQLModel


class Position(IntEnum):
    GKP = 1
    DEF = 2
    MID = 3
    FWD = 4


class PlayerStatus(StrEnum):
    a = "a"  # available
    d = "d"  # doubtful
    i = "i"  # injured
    s = "s"  # suspended
    u = "u"  # unavailable
    n = "n"  # not in squad


class ChipName(StrEnum):
    wildcard = "wildcard"
    freehit = "freehit"
    bboost = "bboost"
    triple_captain = "3xc"  # FPL's "3xc" is not a valid Python name


class LeagueEligibility(StrEnum):
    eligible = "eligible"
    skipped_public = "skipped_public"
    skipped_size = "skipped_size"


class RunKind(StrEnum):
    reference = "reference"
    entry = "entry"
    league = "league"


class RunStatus(StrEnum):
    pending = "pending"
    running = "running"
    complete = "complete"
    partial = "partial"
    failed = "failed"


class NarrativeStatus(StrEnum):
    not_requested = "not_requested"
    generating = "generating"
    ok = "ok"
    unavailable_no_key = "unavailable_no_key"
    unavailable_api_error = "unavailable_api_error"
    unavailable_refused = "unavailable_refused"
    unavailable_budget = "unavailable_budget"
    rejected_grounding = "rejected_grounding"


def _enum_labels(enum: type[Enum]) -> list[str]:
    """What the database stores: the text of a string enum, the name of an integer one."""
    return [member.value if isinstance(member.value, str) else member.name for member in enum]


def _enum_type(enum: type[Enum]) -> EnumType:
    """A PostgreSQL enum type, so the database itself refuses an unknown value."""
    return EnumType(enum, name=f"{enum.__name__.lower()}_enum", values_callable=_enum_labels)


TIMESTAMP = DateTime(timezone=True)
ONE_DECIMAL = Numeric(4, 1)
USD = Numeric(10, 4)
NULLABLE_JSON = JSON(none_as_null=True)

POSITION = _enum_type(Position)
PLAYER_STATUS = _enum_type(PlayerStatus)
CHIP_NAME = _enum_type(ChipName)
LEAGUE_ELIGIBILITY = _enum_type(LeagueEligibility)
RUN_KIND = _enum_type(RunKind)
RUN_STATUS = _enum_type(RunStatus)
NARRATIVE_STATUS = _enum_type(NarrativeStatus)

# FPL assigns these ids; the database must never generate one.
FPL_ID: dict[str, Any] = {"autoincrement": False}


# --- FPL reference data ---


class Team(SQLModel, table=True):
    id: int = Field(primary_key=True, sa_column_kwargs=FPL_ID)
    name: str
    short_name: str
    strength: int | None = None
    updated_at: datetime = Field(sa_type=TIMESTAMP)


class Player(SQLModel, table=True):
    id: int = Field(primary_key=True, sa_column_kwargs=FPL_ID)
    web_name: str
    first_name: str
    second_name: str
    team_id: int = Field(foreign_key="team.id")
    position: Position = Field(sa_type=POSITION)
    removed: bool
    updated_at: datetime = Field(sa_type=TIMESTAMP)


class Gameweek(SQLModel, table=True):
    id: int = Field(primary_key=True, sa_column_kwargs=FPL_ID)
    name: str
    deadline_time: datetime = Field(sa_type=TIMESTAMP)
    is_previous: bool
    is_current: bool
    is_next: bool
    finished: bool
    data_checked: bool
    updated_at: datetime = Field(sa_type=TIMESTAMP)


class PlayerGameweekSnapshot(SQLModel, table=True):
    """A player in the run-up to `gameweek`, updated in place until its deadline."""

    player_id: int = Field(primary_key=True, foreign_key="player.id")
    gameweek: int = Field(primary_key=True, foreign_key="gameweek.id")
    now_cost: int
    cost_change_event: int
    cost_change_start: int
    form: Decimal = Field(sa_type=ONE_DECIMAL)
    selected_by_percent: Decimal = Field(sa_type=ONE_DECIMAL)
    ep_next: Decimal | None = Field(default=None, sa_type=ONE_DECIMAL)
    points_per_game: Decimal = Field(sa_type=ONE_DECIMAL)
    total_points: int
    minutes: int
    status: PlayerStatus = Field(sa_type=PLAYER_STATUS)
    chance_of_playing_next_round: int | None = None
    news: str
    news_added: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    transfers_in_event: int
    transfers_out_event: int
    captured_at: datetime = Field(sa_type=TIMESTAMP)


class Fixture(SQLModel, table=True):
    id: int = Field(primary_key=True, sa_column_kwargs=FPL_ID)
    gameweek: int | None = Field(default=None, foreign_key="gameweek.id", index=True)
    kickoff_time: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    team_h_id: int = Field(foreign_key="team.id", index=True)
    team_a_id: int = Field(foreign_key="team.id", index=True)
    team_h_difficulty: int
    team_a_difficulty: int
    started: bool
    finished: bool
    team_h_score: int | None = None
    team_a_score: int | None = None
    updated_at: datetime = Field(sa_type=TIMESTAMP)


class ChipWindow(SQLModel, table=True):
    id: int = Field(primary_key=True, sa_column_kwargs=FPL_ID)
    name: ChipName = Field(sa_type=CHIP_NAME)
    number: int
    start_event: int
    stop_event: int


# --- Managers, picks and leagues ---


class Manager(SQLModel, table=True):
    __table_args__ = (
        Index("ix_manager_only_one_me", "is_me", unique=True, postgresql_where=text("is_me")),
    )

    id: int = Field(primary_key=True, sa_column_kwargs=FPL_ID)
    entry_name: str
    player_name: str
    is_me: bool
    started_event: int | None = None
    updated_at: datetime = Field(sa_type=TIMESTAMP)


class ManagerGameweek(SQLModel, table=True):
    manager_id: int = Field(primary_key=True, foreign_key="manager.id")
    gameweek: int = Field(primary_key=True, foreign_key="gameweek.id")
    points: int
    total_points: int
    rank: int | None = None
    overall_rank: int | None = None
    bank: int
    value: int
    event_transfers: int
    event_transfers_cost: int
    points_on_bench: int
    active_chip: ChipName | None = Field(default=None, sa_type=CHIP_NAME)


# The next four have no id of their own: the unique key is the primary key.


class ChipPlay(SQLModel, table=True):
    manager_id: int = Field(primary_key=True, foreign_key="manager.id")
    name: ChipName = Field(primary_key=True, sa_type=CHIP_NAME)
    gameweek: int = Field(primary_key=True, foreign_key="gameweek.id")
    played_at: datetime = Field(sa_type=TIMESTAMP)


class GameweekPick(SQLModel, table=True):
    __table_args__ = (Index("ix_gameweekpick_gameweek_manager_id", "gameweek", "manager_id"),)

    manager_id: int = Field(primary_key=True, foreign_key="manager.id")
    gameweek: int = Field(primary_key=True, foreign_key="gameweek.id")
    element_id: int = Field(primary_key=True, foreign_key="player.id")
    position: int
    multiplier: int
    is_captain: bool
    is_vice_captain: bool


class LeagueEntry(SQLModel, table=True):
    __table_args__ = (Index("ix_leagueentry_league_id_gameweek", "league_id", "gameweek"),)

    league_id: int = Field(primary_key=True, foreign_key="minileague.id")
    manager_id: int = Field(primary_key=True, foreign_key="manager.id")
    gameweek: int = Field(primary_key=True, foreign_key="gameweek.id")
    rank: int
    last_rank: int
    total: int
    event_total: int


class ManagerTransfer(SQLModel, table=True):
    """One transfer of the manager's own. A transferred player may have left the game: no FK."""

    __table_args__ = (
        Index("ix_managertransfer_manager_id_element_in_id", "manager_id", "element_in_id"),
    )

    manager_id: int = Field(primary_key=True, foreign_key="manager.id")
    time: datetime = Field(primary_key=True, sa_type=TIMESTAMP)
    gameweek: int = Field(foreign_key="gameweek.id")
    element_in_id: int = Field(primary_key=True)
    element_in_cost: int
    element_out_id: int
    element_out_cost: int


class MiniLeague(SQLModel, table=True):
    id: int = Field(primary_key=True, sa_column_kwargs=FPL_ID)
    name: str
    league_type: str  # FPL's raw value, never coerced
    size: int
    eligibility: LeagueEligibility = Field(sa_type=LEAGUE_ELIGIBILITY)
    discovered_at: datetime = Field(sa_type=TIMESTAMP)


# --- Runs and stored outputs ---


class IngestionRun(SQLModel, table=True):
    __table_args__ = (
        Index(
            "ix_ingestionrun_kind_target_id_gameweek_started_at",
            "kind",
            "target_id",
            "gameweek",
            "started_at",
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    kind: RunKind = Field(sa_type=RUN_KIND)
    target_id: int | None = None
    gameweek: int | None = None
    status: RunStatus = Field(sa_type=RUN_STATUS)
    started_at: datetime = Field(sa_type=TIMESTAMP)
    finished_at: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    request_count: int = 0
    failed_entry_ids: list[int] = Field(default_factory=list, sa_type=JSON)
    error: str | None = None


class Report(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint(
            "manager_id", "gameweek", "facts_hash", name="uq_report_manager_id_gameweek_facts_hash"
        ),
        Index(
            "ix_report_manager_id_gameweek_generated_at", "manager_id", "gameweek", "generated_at"
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    manager_id: int = Field(foreign_key="manager.id")
    gameweek: int
    squad_as_of_gameweek: int
    facts: dict[str, Any] = Field(sa_type=JSON)
    facts_hash: str
    summary: dict[str, Any] | None = Field(default=None, sa_type=NULLABLE_JSON)
    summary_status: NarrativeStatus = Field(sa_type=NARRATIVE_STATUS)
    narrative_input_hash: str | None = None
    prompt_version: str | None = None
    summary_carried_from: uuid.UUID | None = Field(default=None, foreign_key="report.id")
    summary_error: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal | None = Field(default=None, sa_type=USD)
    narrative_generated_at: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    generated_at: datetime = Field(sa_type=TIMESTAMP)


class StrategyResult(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint(
            "manager_id",
            "gameweek",
            "strategy_id",
            "league_id",
            "facts_hash",
            name="uq_strategyresult_key",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    manager_id: int = Field(foreign_key="manager.id")
    gameweek: int
    strategy_id: str
    league_id: int | None = Field(default=None, foreign_key="minileague.id")
    facts: dict[str, Any] = Field(sa_type=JSON)
    verdict: dict[str, Any] = Field(sa_type=JSON)
    facts_hash: str
    explanation: dict[str, Any] | None = Field(default=None, sa_type=NULLABLE_JSON)
    explanation_status: NarrativeStatus = Field(sa_type=NARRATIVE_STATUS)
    explanation_input_hash: str | None = None
    prompt_version: str | None = None
    explanation_carried_from: uuid.UUID | None = Field(
        default=None, foreign_key="strategyresult.id"
    )
    explanation_error: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal | None = Field(default=None, sa_type=USD)
    narrative_generated_at: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    generated_at: datetime = Field(sa_type=TIMESTAMP)
