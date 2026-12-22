"""Response models shared by the endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, PlainSerializer


def _to_utc_seconds(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# UTC, whole seconds, always a trailing Z in JSON.
UtcDateTime = Annotated[
    AwareDatetime, PlainSerializer(_to_utc_seconds, return_type=str, when_used="json")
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


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any]


class ErrorResponse(BaseModel):
    """The body of every non-2xx response."""

    error: ErrorDetail
