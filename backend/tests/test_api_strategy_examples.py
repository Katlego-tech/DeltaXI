"""The served body of the four strategies whose detail has no example in the API design.

The frontend builds these screens from the files compared here, `strategy_detail_{id}.json`. They
are this route's own output for the worked squad (real players in a constructed squad), with the
times of the design's other examples in place of the times of the test.
"""

from datetime import datetime

import pytest
from test_api_strategies import CAPTAINCY, LISTED, Json, detail, example, served_now
from test_api_strategies import board as board  # fixtures
from test_api_strategies import now as now
from test_api_strategies import ready as ready
from test_api_strategies import stored as stored
from test_strategies import default_settings  # noqa: F401  (an autouse fixture)

from app.api.strategies import StrategyDetailResponse

IDS = ["template", "differentials", "fixture_swings", "chips"]


def with_the_design_times(body: Json) -> Json:
    source = CAPTAINCY["squad_facts"]["source"]
    return body | {
        "generated_at": CAPTAINCY["generated_at"],
        "squad_facts": body["squad_facts"] | {"source": source},
    }


@pytest.mark.parametrize("strategy_id", IDS)
async def test_the_example_is_what_the_route_serves(
    strategy_id: str, board: None, now: datetime
) -> None:
    body = await detail(f"{strategy_id}?narrative=false")
    committed = example(f"strategy_detail_{strategy_id}")
    assert with_the_design_times(body) == committed
    assert body == served_now(committed, now)


@pytest.mark.parametrize("strategy_id", IDS)
def test_the_example_round_trips_and_agrees_with_the_list(strategy_id: str) -> None:
    body = example(f"strategy_detail_{strategy_id}")
    assert StrategyDetailResponse.model_validate(body).model_dump(mode="json") == body
    [row] = [row for row in LISTED["strategies"] if row["strategy_id"] == strategy_id]
    assert (body["title"], body["verdict"]) == (row["title"], row["verdict"])
    assert body["squad_facts"] == CAPTAINCY["squad_facts"]
