"""Response models shared by the endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, BeforeValidator, PlainSerializer

from app.models import LeagueEligibility, PlayerStatus, Position


def _to_utc_seconds(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# UTC, whole seconds, always a trailing Z in JSON.
UtcDateTime = Annotated[
    AwareDatetime, PlainSerializer(_to_utc_seconds, return_type=str, when_used="json")
]

# GKP, DEF, MID or FWD in JSON, not the integer the enum holds.
PositionName = Annotated[
    Position,
    BeforeValidator(lambda value: Position.__members__.get(value, value)),
    PlainSerializer(lambda position: position.name, return_type=str, when_used="json"),
]

Status = Literal["complete", "partial", "stale"]
StaleReason = Literal["upstream_down", "refresh_failed", "awaiting_ingest", "refresh_overdue"]


class StaleInfo(BaseModel):
    reason: StaleReason
    since: UtcDateTime
    age_seconds: int
    last_error: str | None


class PartialLeague(BaseModel):
    league_id: int
    n_entries: int
    expected_entries: int
    missing_entry_ids: list[int]
    missing_count: int


class PartialInfo(BaseModel):
    leagues: list[PartialLeague]


class Envelope(BaseModel):
    """The fields at the top level of every 200 body."""

    gameweek: int | None
    status: Status
    partial: PartialInfo | None
    stale: StaleInfo | None


NarrativeState = Literal["ok", "carried", "generating", "absent"]
NarrativeReason = Literal[
    "no_key", "api_error", "refused", "rejected_grounding", "ceiling_reached", "not_requested"
]


class NarrativeSentence(BaseModel):
    text: str
    kind: Literal["specific", "general"]
    fact_refs: list[str]  # absolute JSON Pointers


class NarrativeCommon(BaseModel):
    state: NarrativeState
    reason: NarrativeReason | None  # only when absent
    generated_at: UtcDateTime | None
    model: str | None
    carried_from_generated_at: UtcDateTime | None  # only when carried
    poll_after_seconds: int | None  # only when generating


class ReportNarrative(NarrativeCommon):
    sentences: list[NarrativeSentence] | None


class StrategyNarrative(NarrativeCommon):
    explanation: list[NarrativeSentence] | None  # the strategy in general terms
    application: list[NarrativeSentence] | None  # what it means for my squad


class LeagueRef(BaseModel):
    league_id: int
    name: str
    eligibility: LeagueEligibility
    size: int
    size_cap: int
    skip_reason: str | None
    analysed: bool


class LeaguesSummary(BaseModel):
    size_cap: int
    eligible_count: int
    skipped_public_count: int
    skipped_size_count: int
    leagues: list[LeagueRef]  # eligible, skipped_size, skipped_public; then by league_id


class SquadPick(BaseModel):
    element_id: int
    web_name: str
    first_name: str
    second_name: str
    team_id: int
    team_short_name: str
    team_name: str
    position: PositionName
    squad_slot: int  # 1 to 15, the bench from 12
    multiplier: int
    is_captain: bool
    is_vice_captain: bool
    now_cost: int  # tenths of £m
    status: PlayerStatus
    chance_of_playing_next_round: int | None  # null is "no news", never 100
    news: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any]


class ErrorResponse(BaseModel):
    """The body of every non-2xx response."""

    error: ErrorDetail
