"""Narratives written on demand: served when stored, generated when not.

A request never waits for Claude. It serves the text stored for exactly these facts, or carries
over an earlier one that still holds, or starts a background generation and says so. What is being
written, and in which columns it is stored, is the business of an `Artifact`.
"""

import json
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import ColumnElement
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import open_session
from app.models import NarrativeStatus, Player, Report, StrategyResult, Team
from app.narrative import prompts
from app.narrative.client import Narrator
from app.narrative.grounding import (
    Catalogue,
    CataloguePlayer,
    CatalogueTeam,
    GroundingViolation,
    OutputKind,
    cited_value,
    validate,
)
from app.schemas import NarrativeCommon, NarrativeReason, NarrativeSentence, NarrativeState

type Json = dict[str, Any]
type Row = Report | StrategyResult

POLL_AFTER_SECONDS = 5
# Longer than two calls with all their retries, so a generation this old died with its process.
GENERATION_DEADLINE = timedelta(minutes=15)

# The same question would very likely end the same way.
_FINAL: dict[NarrativeStatus, NarrativeReason] = {
    NarrativeStatus.unavailable_refused: "refused",
    NarrativeStatus.rejected_grounding: "rejected_grounding",
}


@dataclass(frozen=True)
class Columns:
    """What a table calls the parts of its narrative. The two tables share the other columns."""

    text: str
    status: str
    input_hash: str
    carried_from: str
    error: str


class Artifact[Block: NarrativeCommon](ABC):
    """One narrative: the row whose facts are served, and what is written about them."""

    kind: ClassVar[OutputKind]
    columns: ClassVar[Columns]
    key: ClassVar[tuple[str, ...]]  # rows that agree on these columns differ only in their facts
    sections: ClassVar[tuple[str, ...]]  # the lists of sentences in the text
    schema: ClassVar[dict[str, object]]
    block: type[Block]
    strategy_id: str | None = None

    def __init__(self, row: Row, payload: Json) -> None:
        self.row = row
        self.payload = payload
        self.facts_json = prompts.serialise(payload)

    @abstractmethod
    def task(self) -> str:
        """What Claude is asked to do with the facts."""

    @abstractmethod
    async def payloads_of(self, session: AsyncSession, row: Row) -> Sequence[Json]:
        """What may have been sent for the text now stored on `row`, as far as it is known."""

    def check(self, output: object, catalogue: Catalogue) -> list[GroundingViolation]:
        return validate(output, self.payload, catalogue, self.kind, self.strategy_id)

    def read(self, row: Row, part: str) -> Any:
        return getattr(row, getattr(self.columns, part))

    def write(self, row: Row, **parts: object) -> None:
        for part, value in parts.items():
            setattr(row, getattr(self.columns, part), value)

    def column(self, part: str) -> Any:
        return getattr(type(self.row), getattr(self.columns, part))

    def same_artifact(self) -> list[ColumnElement[bool]]:
        table = type(self.row)
        return [col(getattr(table, name)) == getattr(self.row, name) for name in self.key]


async def read_catalogue(session: AsyncSession) -> Catalogue:
    """Every stored player and team."""
    players = await session.exec(select(Player))
    teams = await session.exec(select(Team))
    return Catalogue(
        players=tuple(
            CataloguePlayer(p.id, p.web_name, p.first_name, p.second_name, p.team_id)
            for p in players
        ),
        teams=tuple(CatalogueTeam(t.id, t.name, t.short_name) for t in teams),
    )


async def spent_usd(session: AsyncSession, manager_id: int, gameweek: int) -> Decimal:
    """What the narratives of this gameweek have cost so far."""
    total = Decimal(0)
    for table in (Report, StrategyResult):
        cost = await session.exec(
            select(func.sum(table.cost_usd)).where(
                table.manager_id == manager_id, table.gameweek == gameweek
            )
        )
        total += cost.one() or 0
    return total


# --- The request path ---


async def serve[Block: NarrativeCommon](
    session: AsyncSession, artifact: Artifact[Block], narrator: Narrator, *, request: bool
) -> Block:
    """The narrative of `artifact`, whose payload must be built from the facts that are served.

    With `request` false the row is only read. Otherwise a generation may be started, and never
    waited for. May commit `session`.
    """
    row = artifact.row
    input_hash = prompts.narrative_input_hash(
        artifact.facts_json, narrator.settings.narrative_model
    )
    if not request:
        stored = await _stored(session, artifact, input_hash)
        return stored or _absent(artifact, "not_requested")
    if block := await _stored_or_in_flight(session, artifact, input_hash):
        return block
    # Another request may be first, in any process, so once the lock is ours we look again.
    await _lock(session, artifact)
    if block := await _stored_or_in_flight(session, artifact, input_hash):
        return block
    if reason := await _unavailable(session, artifact, narrator, input_hash):
        return _absent(artifact, reason)
    now = datetime.now(UTC)
    if await _carry_over(session, artifact, input_hash, narrator.settings.narrative_model, now):
        await session.commit()
        stored = await _stored(session, artifact, input_hash)
        return stored or _absent(artifact, "not_requested")

    artifact.write(
        row,
        status=NarrativeStatus.generating,
        input_hash=input_hash,
        text=None,
        carried_from=None,
        error=None,
    )
    row.prompt_version = prompts.PROMPT_VERSION
    row.narrative_generated_at = now
    row.model = None
    await session.commit()
    narrator.start(_generate(narrator, artifact, started_at=now))
    return _generating(artifact)


async def _stored_or_in_flight[Block: NarrativeCommon](
    session: AsyncSession, artifact: Artifact[Block], input_hash: str
) -> Block | None:
    return await _stored(session, artifact, input_hash) or await _in_flight(session, artifact)


async def _stored[Block: NarrativeCommon](
    session: AsyncSession, artifact: Artifact[Block], input_hash: str
) -> Block | None:
    """Check 1: the text written for, or carried over to, exactly this input."""
    row = artifact.row
    text = artifact.read(row, "text")
    if (
        artifact.read(row, "status") != NarrativeStatus.ok
        or artifact.read(row, "input_hash") != input_hash
        or text is None
    ):
        return None
    origin_id = artifact.read(row, "carried_from")
    origin: Row | None = None
    if origin_id is not None:
        origin = await session.get_one(type(row), origin_id)
    return artifact.block(
        state="ok" if origin is None else "carried",
        reason=None,
        generated_at=row.narrative_generated_at,
        model=row.model,
        carried_from_generated_at=origin.narrative_generated_at if origin else None,
        poll_after_seconds=None,
        **{
            section: [NarrativeSentence(**sentence) for sentence in text[section]]
            for section in artifact.sections
        },
    )


async def _in_flight[Block: NarrativeCommon](
    session: AsyncSession, artifact: Artifact[Block]
) -> Block | None:
    """Check 2: this artifact is being written, if only for earlier facts."""
    table = type(artifact.row)
    running = select(table.id).where(
        *artifact.same_artifact(),
        artifact.column("status") == NarrativeStatus.generating,
        col(table.narrative_generated_at) > datetime.now(UTC) - GENERATION_DEADLINE,
    )
    return _generating(artifact) if (await session.exec(running)).first() else None


async def _lock(session: AsyncSession, artifact: Artifact[Any]) -> None:
    """Lock every row of the artifact until the next commit, and read them again.

    Two requests may serve different rows, if a refresh came between them. The rows are locked
    in one order, so that the two cannot block each other.
    """
    table = type(artifact.row)
    rows = (
        select(table)
        .where(*artifact.same_artifact())
        .order_by(col(table.id))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    (await session.exec(rows)).all()


async def _unavailable(
    session: AsyncSession, artifact: Artifact[Any], narrator: Narrator, input_hash: str
) -> NarrativeReason | None:
    """Checks 3 to 6: why no generation may start now, recorded on the row where it is new."""
    settings, row = narrator.settings, artifact.row
    status: NarrativeStatus = artifact.read(row, "status")
    if not settings.anthropic_api_key:
        await _record(session, artifact, NarrativeStatus.unavailable_no_key)
        return "no_key"
    if status in _FINAL and artifact.read(row, "input_hash") == input_hash:
        return _FINAL[status]
    if status == NarrativeStatus.unavailable_api_error and row.narrative_generated_at:
        cooldown = timedelta(seconds=settings.narrative_api_error_cooldown_s)
        if datetime.now(UTC) - row.narrative_generated_at < cooldown:
            return "api_error"
    if await spent_usd(session, row.manager_id, row.gameweek) >= (
        settings.narrative_budget_usd_per_gw
    ):
        await _record(session, artifact, NarrativeStatus.unavailable_budget)
        return "ceiling_reached"
    return None


async def _record(session: AsyncSession, artifact: Artifact[Any], status: NarrativeStatus) -> None:
    """Write why there is no text, but never over a stored one, if only for another input."""
    if artifact.read(artifact.row, "status") not in (NarrativeStatus.ok, status):
        artifact.write(artifact.row, status=status)
        await session.commit()


async def _carry_over(
    session: AsyncSession, artifact: Artifact[Any], input_hash: str, model: str, now: datetime
) -> bool:
    """Check 7: use the newest text of this artifact if it holds for these facts too.

    Validating it again is not enough: a number that changed for one player may still be found at
    another whom the same sentence cites. So the facts it cites must be the same as when it was
    written.
    """
    row, table = artifact.row, type(artifact.row)
    # The two newest: the served row may be the newest and not hold, which must not hide the next.
    newest_first = (
        select(table)
        .where(
            *artifact.same_artifact(),
            artifact.column("status") == NarrativeStatus.ok,
            table.prompt_version == prompts.PROMPT_VERSION,
        )
        .order_by(col(table.generated_at).desc())
        .limit(2)
    )
    source: Row | None = None
    candidates: list[Any] = list((await session.exec(newest_first)).all())
    for found in candidates:
        if await _holds(session, artifact, found, model):
            source = found
            break
    if source is None:
        return False
    text = artifact.read(source, "text")
    if source.id != row.id:
        origin = artifact.read(source, "carried_from") or source.id
        artifact.write(row, text=text, status=NarrativeStatus.ok, carried_from=origin, error=None)
        row.prompt_version, row.model = source.prompt_version, source.model
        _add_usage(row)
    artifact.write(row, input_hash=input_hash)
    # A text that stays on the row it was written for keeps its own time.
    if artifact.read(row, "carried_from") is not None:
        row.narrative_generated_at = now
    return True


async def _holds(session: AsyncSession, artifact: Artifact[Any], source: Row, model: str) -> bool:
    """Whether the text on `source` cites only unchanged facts and is valid for these facts."""
    text = artifact.read(source, "text")
    if text is None:
        return False
    old_payload = await _payload_behind(session, artifact, source, model)
    if old_payload is None or not cites_unchanged_facts(text, old_payload, artifact.payload):
        return False
    return not artifact.check(text, await read_catalogue(session))


async def _payload_behind(
    session: AsyncSession, artifact: Artifact[Any], source: Row, model: str
) -> Json | None:
    """The payload the text on `source` was validated against. Its hash proves which one it was."""
    wanted = artifact.read(source, "input_hash")
    for payload in await artifact.payloads_of(session, source):
        if prompts.narrative_input_hash(prompts.serialise(payload), model) == wanted:
            return payload
    return None


def cites_unchanged_facts(
    text: Mapping[str, Any], old: Mapping[str, Any], new: Mapping[str, Any]
) -> bool:
    """Whether every fact the text cites is in both payloads, with the same type and value."""
    sentences = [s for section in text.values() if isinstance(section, list) for s in section]
    for pointer in (pointer for sentence in sentences for pointer in sentence["fact_refs"]):
        before, after = cited_value(pointer, old), cited_value(pointer, new)
        # Compared as JSON, because in Python 1 == 1.0 == True.
        if before is None or (
            json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True)
        ):
            return False
    return True


def _add_usage(
    row: Row, input_tokens: int = 0, output_tokens: int = 0, cost_usd: Decimal = Decimal(0)
) -> None:
    """A row sums all its generations, so that no spend drops out of the ceiling."""
    row.input_tokens = (row.input_tokens or 0) + input_tokens
    row.output_tokens = (row.output_tokens or 0) + output_tokens
    row.cost_usd = (row.cost_usd or Decimal(0)) + cost_usd


def _generating[Block: NarrativeCommon](artifact: Artifact[Block]) -> Block:
    return _without_text(artifact, "generating", None, POLL_AFTER_SECONDS)


def _absent[Block: NarrativeCommon](artifact: Artifact[Block], reason: NarrativeReason) -> Block:
    return _without_text(artifact, "absent", reason, None)


def _without_text[Block: NarrativeCommon](
    artifact: Artifact[Block],
    state: NarrativeState,
    reason: NarrativeReason | None,
    poll_after_seconds: int | None,
) -> Block:
    return artifact.block(
        state=state,
        reason=reason,
        generated_at=None,
        model=None,
        carried_from_generated_at=None,
        poll_after_seconds=poll_after_seconds,
        **dict.fromkeys(artifact.sections),
    )


# --- The background generation ---


async def _generate(narrator: Narrator, artifact: Artifact[Any], *, started_at: datetime) -> None:
    """Write the text of one row. `started_at` is the mark that the row is still ours."""
    table, row_id = type(artifact.row), artifact.row.id
    async with narrator.slots:
        async with open_session(narrator.engine) as session:
            row: Row = await session.get_one(table, row_id, with_for_update=True)
            if not _is_ours(artifact, row, started_at):
                return
            # The wait for a slot does not count towards the deadline.
            started_at = row.narrative_generated_at = datetime.now(UTC)
            catalogue = await read_catalogue(session)
            await session.commit()

        def check(output: object) -> list[GroundingViolation]:
            return artifact.check(output, catalogue)

        result = await narrator.generate(
            task=artifact.task(),
            schema=artifact.schema,
            check=check,
            context={
                "kind": artifact.kind,
                "strategy_id": artifact.strategy_id,
                "manager_id": row.manager_id,
                "gameweek": row.gameweek,
                "narrative_input_hash": artifact.read(row, "input_hash"),
            },
        )
        async with open_session(narrator.engine) as session:
            row = await session.get_one(table, row_id, with_for_update=True)
            _add_usage(row, result.input_tokens, result.output_tokens, result.cost_usd)
            if _is_ours(artifact, row, started_at):
                artifact.write(row, text=result.output, status=result.status, error=result.error)
                row.model = result.model
                row.narrative_generated_at = datetime.now(UTC)
            await session.commit()


def _is_ours(artifact: Artifact[Any], row: Row, started_at: datetime) -> bool:
    return (
        artifact.read(row, "status") == NarrativeStatus.generating
        and row.narrative_generated_at == started_at
    )
