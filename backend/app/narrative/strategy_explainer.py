"""The written explanation of a strategy and what it means for the squad."""

from collections.abc import Iterator, Sequence
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import Report, StrategyResult
from app.narrative import prompts
from app.narrative.client import Narrator
from app.narrative.on_demand import Artifact, Columns, Json, Row, serve
from app.narrative.report_summary import report_payload, stored_facts
from app.report.facts import SquadFacts
from app.schemas import StrategyNarrative
from app.strategies import get_strategy

# Identity, timestamps and ids no sentence has a use for. The report's payload has none either.
_LEFT_OUT = frozenset(
    {"fixture_id", "kickoff_time", "opponent_team_id", "my_manager_id", "leader_manager_id"}
)


def strategy_payload(result: StrategyResult, squad: SquadFacts) -> Json:
    """What Claude is told: one strategy's facts and verdict, and my players who are in them."""
    base = f"/strategies/{result.strategy_id}/facts"
    verdict = result.verdict | {"fact_refs": [base + ref for ref in result.verdict["fact_refs"]]}
    mentioned = {str(element_id) for element_id in _element_ids(result.facts)}
    players = report_payload(squad)["squad"]["players"]
    return {
        "gameweek": result.gameweek,
        "squad_as_of_gameweek": result.facts["squad_as_of_gameweek"],
        "squad_from_gameweek": squad.squad_from_gameweek,
        "squad": {"players": {id_: facts for id_, facts in players.items() if id_ in mentioned}},
        "strategies": {
            result.strategy_id: {"facts": _trimmed(result.facts), "verdict": verdict},
        },
    }


def _trimmed(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _trimmed(item) for key, item in value.items() if key not in _LEFT_OUT}
    return [_trimmed(item) for item in value] if isinstance(value, list) else value


def _element_ids(value: Any) -> Iterator[int]:
    """The players in some facts: each `element_id`, and the items of each `..._player_ids`."""
    if isinstance(value, list):
        for item in value:
            yield from _element_ids(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "element_id":
                yield item
            elif key.endswith("_player_ids"):
                yield from item
            else:
                yield from _element_ids(item)


class StrategyExplanationArtifact(Artifact[StrategyNarrative]):
    kind = "strategy"
    columns = Columns(
        text="explanation",
        status="explanation_status",
        input_hash="explanation_input_hash",
        carried_from="explanation_carried_from",
        error="explanation_error",
    )
    key = ("manager_id", "gameweek", "strategy_id", "league_id")
    sections = ("explanation", "application")
    schema = prompts.STRATEGY_EXPLANATION_SCHEMA
    block = StrategyNarrative

    def __init__(self, result: StrategyResult, payload: Json) -> None:
        super().__init__(result, payload)
        self.strategy_id = result.strategy_id
        self.title = get_strategy(result.strategy_id).title

    def task(self) -> str:
        return prompts.STRATEGY_EXPLANATION_TASK.format(
            strategy_id=self.strategy_id,
            title=self.title,
            gameweek=self.payload["gameweek"],
            facts_json=self.facts_json,
        )

    async def payloads_of(self, session: AsyncSession, row: Row) -> Sequence[Json]:
        """One for each squad of the gameweek: a row does not say which one it was sent with."""
        if not isinstance(row, StrategyResult):
            return []
        reports = await session.exec(
            select(Report)
            .where(Report.manager_id == row.manager_id, Report.gameweek == row.gameweek)
            .order_by(col(Report.generated_at).desc())
        )
        squads = [facts for report in reports if (facts := stored_facts(report))]
        return [strategy_payload(row, squad) for squad in squads]


async def explanation_block(
    session: AsyncSession,
    result: StrategyResult,
    squad: SquadFacts,
    narrator: Narrator,
    *,
    request: bool,
) -> StrategyNarrative:
    """The explanation of `result`, served next to its facts and to `squad`. See `serve`."""
    artifact = StrategyExplanationArtifact(result, strategy_payload(result, squad))
    return await serve(session, artifact, narrator, request=request)
