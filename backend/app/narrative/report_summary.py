"""The written summary of a squad report."""

from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import Report
from app.narrative import prompts
from app.narrative.client import Narrator
from app.narrative.on_demand import Artifact, Columns, Json, Row, serve
from app.report.facts import SquadFacts, report_counts
from app.schemas import ReportNarrative


def report_payload(facts: SquadFacts) -> dict[str, Any]:
    """What Claude is told: the squad without identity, fetch times, ids or prices paid."""
    squad = facts.model_dump(
        mode="json",
        exclude={
            "manager_id": True,
            "gameweek": True,
            "squad_as_of_gameweek": True,
            "squad_from_gameweek": True,
            "source": True,
            "holdings": True,
            "players": {
                "__all__": {
                    "news_added": True,
                    "fixtures": {"__all__": {"fixture_id", "kickoff_time", "opponent_team_id"}},
                }
            },
        },
    )
    if squad["overall_rank"] is None:
        del squad["overall_rank"]
    for flag in squad["flags"]:
        flag["fact_refs"] = [f"/squad{pointer}" for pointer in flag["fact_refs"]]
    return {
        "gameweek": facts.gameweek,
        "squad_as_of_gameweek": facts.squad_as_of_gameweek,
        "squad_from_gameweek": facts.squad_from_gameweek,
        "squad": squad,
        "counts": report_counts(facts).model_dump(mode="json"),
    }


def stored_facts(report: Report, *, past: bool = False) -> SquadFacts | None:
    """The facts of a row, or None when they were stored before facts took their present shape.

    Nothing rebuilds the report on a `past` gameweek. One without `squad_from_gameweek` was built
    from the squad of the gameweek before it, whatever chip was played, so that is what it says.
    """
    facts = report.facts
    if past:
        facts = {"squad_from_gameweek": report.squad_as_of_gameweek, **facts}
    try:
        return SquadFacts.model_validate(facts)
    except ValidationError:
        return None


class ReportSummaryArtifact(Artifact[ReportNarrative]):
    kind = "report"
    columns = Columns(
        text="summary",
        status="summary_status",
        input_hash="narrative_input_hash",
        carried_from="summary_carried_from",
        error="summary_error",
    )
    key = ("manager_id", "gameweek")
    sections = ("sentences",)
    schema = prompts.REPORT_SUMMARY_SCHEMA
    block = ReportNarrative

    def task(self) -> str:
        return prompts.REPORT_SUMMARY_TASK.format(
            gameweek=self.payload["gameweek"], facts_json=self.facts_json
        )

    async def payloads_of(self, session: AsyncSession, row: Row) -> Sequence[Json]:
        facts = stored_facts(row) if isinstance(row, Report) else None
        return [report_payload(facts)] if facts else []


async def narrative_block(
    session: AsyncSession, report: Report, facts: SquadFacts, narrator: Narrator, *, request: bool
) -> ReportNarrative:
    """The summary of `report`, served next to `facts`, which are its own. See `serve`."""
    artifact = ReportSummaryArtifact(report, report_payload(facts))
    return await serve(session, artifact, narrator, request=request)
