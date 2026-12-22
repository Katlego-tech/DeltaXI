"""Create every table, constraint and index of the domain model.

Revision ID: 0001
Revises: none
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ENUM

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None

# Created and dropped once each, because several tables share a type.
CHIP_NAME = ENUM("wildcard", "freehit", "bboost", "3xc", name="chipname_enum", create_type=False)
RUN_KIND = ENUM("reference", "entry", "league", name="runkind_enum", create_type=False)
RUN_STATUS = ENUM(
    "pending", "running", "complete", "partial", "failed", name="runstatus_enum", create_type=False
)
LEAGUE_ELIGIBILITY = ENUM(
    "eligible", "skipped_public", "skipped_size", name="leagueeligibility_enum", create_type=False
)
POSITION = ENUM("GKP", "DEF", "MID", "FWD", name="position_enum", create_type=False)
NARRATIVE_STATUS = ENUM(
    "not_requested",
    "generating",
    "ok",
    "unavailable_no_key",
    "unavailable_api_error",
    "unavailable_refused",
    "unavailable_budget",
    "rejected_grounding",
    name="narrativestatus_enum",
    create_type=False,
)
PLAYER_STATUS = ENUM("a", "d", "i", "s", "u", "n", name="playerstatus_enum", create_type=False)
ENUMS = (
    CHIP_NAME,
    RUN_KIND,
    RUN_STATUS,
    LEAGUE_ELIGIBILITY,
    POSITION,
    NARRATIVE_STATUS,
    PLAYER_STATUS,
)


def upgrade() -> None:
    for enum in ENUMS:
        enum.create(op.get_bind())
    op.create_table(
        "chipwindow",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", CHIP_NAME, nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("start_event", sa.Integer(), nullable=False),
        sa.Column("stop_event", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "gameweek",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("deadline_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_previous", sa.Boolean(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("is_next", sa.Boolean(), nullable=False),
        sa.Column("finished", sa.Boolean(), nullable=False),
        sa.Column("data_checked", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "ingestionrun",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", RUN_KIND, nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("gameweek", sa.Integer(), nullable=True),
        sa.Column("status", RUN_STATUS, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("failed_entry_ids", sa.JSON(), nullable=False),
        sa.Column("error", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ingestionrun_kind_target_id_gameweek_started_at",
        "ingestionrun",
        ["kind", "target_id", "gameweek", "started_at"],
    )
    op.create_table(
        "manager",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("entry_name", sa.String(), nullable=False),
        sa.Column("player_name", sa.String(), nullable=False),
        sa.Column("is_me", sa.Boolean(), nullable=False),
        sa.Column("started_event", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_manager_only_one_me",
        "manager",
        ["is_me"],
        unique=True,
        postgresql_where=sa.text("is_me"),
    )
    op.create_table(
        "minileague",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("league_type", sa.String(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("eligibility", LEAGUE_ELIGIBILITY, nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "team",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("short_name", sa.String(), nullable=False),
        sa.Column("strength", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "chipplay",
        sa.Column("manager_id", sa.Integer(), nullable=False),
        sa.Column("name", CHIP_NAME, nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("played_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["gameweek"], ["gameweek.id"]),
        sa.ForeignKeyConstraint(["manager_id"], ["manager.id"]),
        sa.PrimaryKeyConstraint("manager_id", "name", "gameweek"),
    )
    op.create_table(
        "fixture",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=True),
        sa.Column("kickoff_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("team_h_id", sa.Integer(), nullable=False),
        sa.Column("team_a_id", sa.Integer(), nullable=False),
        sa.Column("team_h_difficulty", sa.Integer(), nullable=False),
        sa.Column("team_a_difficulty", sa.Integer(), nullable=False),
        sa.Column("started", sa.Boolean(), nullable=False),
        sa.Column("finished", sa.Boolean(), nullable=False),
        sa.Column("team_h_score", sa.Integer(), nullable=True),
        sa.Column("team_a_score", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["gameweek"], ["gameweek.id"]),
        sa.ForeignKeyConstraint(["team_a_id"], ["team.id"]),
        sa.ForeignKeyConstraint(["team_h_id"], ["team.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fixture_gameweek", "fixture", ["gameweek"])
    op.create_index("ix_fixture_team_a_id", "fixture", ["team_a_id"])
    op.create_index("ix_fixture_team_h_id", "fixture", ["team_h_id"])
    op.create_table(
        "leagueentry",
        sa.Column("league_id", sa.Integer(), nullable=False),
        sa.Column("manager_id", sa.Integer(), nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("last_rank", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("event_total", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["gameweek"], ["gameweek.id"]),
        sa.ForeignKeyConstraint(["league_id"], ["minileague.id"]),
        sa.ForeignKeyConstraint(["manager_id"], ["manager.id"]),
        sa.PrimaryKeyConstraint("league_id", "manager_id", "gameweek"),
    )
    op.create_index("ix_leagueentry_league_id_gameweek", "leagueentry", ["league_id", "gameweek"])
    op.create_table(
        "managergameweek",
        sa.Column("manager_id", sa.Integer(), nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column("total_points", sa.Integer(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("overall_rank", sa.Integer(), nullable=True),
        sa.Column("bank", sa.Integer(), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.Column("event_transfers", sa.Integer(), nullable=False),
        sa.Column("event_transfers_cost", sa.Integer(), nullable=False),
        sa.Column("points_on_bench", sa.Integer(), nullable=False),
        sa.Column("active_chip", CHIP_NAME, nullable=True),
        sa.ForeignKeyConstraint(["gameweek"], ["gameweek.id"]),
        sa.ForeignKeyConstraint(["manager_id"], ["manager.id"]),
        sa.PrimaryKeyConstraint("manager_id", "gameweek"),
    )
    op.create_table(
        "managertransfer",
        sa.Column("manager_id", sa.Integer(), nullable=False),
        sa.Column("time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("element_in_id", sa.Integer(), nullable=False),
        sa.Column("element_in_cost", sa.Integer(), nullable=False),
        sa.Column("element_out_id", sa.Integer(), nullable=False),
        sa.Column("element_out_cost", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["gameweek"], ["gameweek.id"]),
        sa.ForeignKeyConstraint(["manager_id"], ["manager.id"]),
        sa.PrimaryKeyConstraint("manager_id", "time", "element_in_id"),
    )
    op.create_index(
        "ix_managertransfer_manager_id_element_in_id",
        "managertransfer",
        ["manager_id", "element_in_id"],
    )
    op.create_table(
        "player",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("web_name", sa.String(), nullable=False),
        sa.Column("first_name", sa.String(), nullable=False),
        sa.Column("second_name", sa.String(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("position", POSITION, nullable=False),
        sa.Column("removed", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["team.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "report",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("manager_id", sa.Integer(), nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("squad_as_of_gameweek", sa.Integer(), nullable=False),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("facts_hash", sa.String(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("summary_status", NARRATIVE_STATUS, nullable=False),
        sa.Column("narrative_input_hash", sa.String(), nullable=True),
        sa.Column("prompt_version", sa.String(), nullable=True),
        sa.Column("summary_carried_from", sa.Uuid(), nullable=True),
        sa.Column("summary_error", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("narrative_generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["manager_id"], ["manager.id"]),
        sa.ForeignKeyConstraint(["summary_carried_from"], ["report.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "manager_id", "gameweek", "facts_hash", name="uq_report_manager_id_gameweek_facts_hash"
        ),
    )
    op.create_index(
        "ix_report_manager_id_gameweek_generated_at",
        "report",
        ["manager_id", "gameweek", "generated_at"],
    )
    op.create_table(
        "strategyresult",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("manager_id", sa.Integer(), nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("strategy_id", sa.String(), nullable=False),
        sa.Column("league_id", sa.Integer(), nullable=True),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("verdict", sa.JSON(), nullable=False),
        sa.Column("facts_hash", sa.String(), nullable=False),
        sa.Column("explanation", sa.JSON(), nullable=True),
        sa.Column("explanation_status", NARRATIVE_STATUS, nullable=False),
        sa.Column("explanation_input_hash", sa.String(), nullable=True),
        sa.Column("prompt_version", sa.String(), nullable=True),
        sa.Column("explanation_carried_from", sa.Uuid(), nullable=True),
        sa.Column("explanation_error", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("narrative_generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["explanation_carried_from"], ["strategyresult.id"]),
        sa.ForeignKeyConstraint(["league_id"], ["minileague.id"]),
        sa.ForeignKeyConstraint(["manager_id"], ["manager.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "manager_id",
            "gameweek",
            "strategy_id",
            "league_id",
            "facts_hash",
            name="uq_strategyresult_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_table(
        "gameweekpick",
        sa.Column("manager_id", sa.Integer(), nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("element_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("multiplier", sa.Integer(), nullable=False),
        sa.Column("is_captain", sa.Boolean(), nullable=False),
        sa.Column("is_vice_captain", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["element_id"], ["player.id"]),
        sa.ForeignKeyConstraint(["gameweek"], ["gameweek.id"]),
        sa.ForeignKeyConstraint(["manager_id"], ["manager.id"]),
        sa.PrimaryKeyConstraint("manager_id", "gameweek", "element_id"),
    )
    op.create_index(
        "ix_gameweekpick_gameweek_manager_id", "gameweekpick", ["gameweek", "manager_id"]
    )
    op.create_table(
        "playergameweeksnapshot",
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("gameweek", sa.Integer(), nullable=False),
        sa.Column("now_cost", sa.Integer(), nullable=False),
        sa.Column("cost_change_event", sa.Integer(), nullable=False),
        sa.Column("cost_change_start", sa.Integer(), nullable=False),
        sa.Column("form", sa.Numeric(precision=4, scale=1), nullable=False),
        sa.Column("selected_by_percent", sa.Numeric(precision=4, scale=1), nullable=False),
        sa.Column("ep_next", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("points_per_game", sa.Numeric(precision=4, scale=1), nullable=False),
        sa.Column("total_points", sa.Integer(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.Column("status", PLAYER_STATUS, nullable=False),
        sa.Column("chance_of_playing_next_round", sa.Integer(), nullable=True),
        sa.Column("news", sa.String(), nullable=False),
        sa.Column("news_added", sa.DateTime(timezone=True), nullable=True),
        sa.Column("transfers_in_event", sa.Integer(), nullable=False),
        sa.Column("transfers_out_event", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["gameweek"], ["gameweek.id"]),
        sa.ForeignKeyConstraint(["player_id"], ["player.id"]),
        sa.PrimaryKeyConstraint("player_id", "gameweek"),
    )


def downgrade() -> None:
    op.drop_table("playergameweeksnapshot")
    op.drop_table("gameweekpick")
    op.drop_table("strategyresult")
    op.drop_table("report")
    op.drop_table("player")
    op.drop_table("managertransfer")
    op.drop_table("managergameweek")
    op.drop_table("leagueentry")
    op.drop_table("fixture")
    op.drop_table("chipplay")
    op.drop_table("team")
    op.drop_table("minileague")
    op.drop_table("manager")
    op.drop_table("ingestionrun")
    op.drop_table("gameweek")
    op.drop_table("chipwindow")
    for enum in ENUMS:
        enum.drop(op.get_bind())
