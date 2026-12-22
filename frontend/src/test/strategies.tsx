import { StrategiesScreen } from "@/components/strategies/strategies-screen";
import { StrategyScreen } from "@/components/strategies/strategy-screen";
import type {
  CaptaincyFacts,
  ChipsFacts,
  DifferentialsFacts,
  FixtureSwingsFacts,
  MiniLeagueFacts,
  NarrativeReason,
  PartialInfo,
  StrategyDetailResponse,
  StrategyFacts,
  StrategyListItem,
  StrategyListResponse,
  StrategyNarrative,
  TemplateFacts,
} from "@/lib/api";
import list from "./fixtures/strategies.json";
import captaincy from "./fixtures/strategy_detail_captaincy.json";
import chips from "./fixtures/strategy_detail_chips.json";
import differentials from "./fixtures/strategy_detail_differentials.json";
import swings from "./fixtures/strategy_detail_fixture_swings.json";
import needsLeague from "./fixtures/strategy_detail_minileague.json";
import league9001 from "./fixtures/strategy_detail_minileague_league_9001.json";
import template from "./fixtures/strategy_detail_template.json";
import { leaguesExample } from "./leagues";
import { mockApi, renderWithQueries } from "./render";

type DetailOf<Facts> = StrategyDetailResponse & { facts: Facts };

/** The worked squad and the invented league 9001, as the endpoints serve them. Every state below is derived from these. */
export const listExample = list as unknown as StrategyListResponse;
export const captaincyExample = captaincy as unknown as DetailOf<CaptaincyFacts>;
export const templateExample = template as unknown as DetailOf<TemplateFacts>;
export const differentialsExample = differentials as unknown as DetailOf<DifferentialsFacts>;
export const swingsExample = swings as unknown as DetailOf<FixtureSwingsFacts>;
export const chipsExample = chips as unknown as DetailOf<ChipsFacts>;
export const needsLeagueExample = needsLeague as unknown as StrategyDetailResponse;
export const leagueExample = league9001 as unknown as DetailOf<MiniLeagueFacts>;

export const withFacts = <Facts extends StrategyFacts>(body: DetailOf<Facts>, facts: Partial<Facts>): DetailOf<Facts> => ({
  ...body,
  facts: { ...body.facts, ...facts },
});

const NO_TEXT = { generated_at: null, model: null, carried_from_generated_at: null, explanation: null, application: null };
export const generating: StrategyNarrative = { ...NO_TEXT, state: "generating", reason: null, poll_after_seconds: 5 };
export const absent = (reason: NarrativeReason): StrategyNarrative => ({
  ...NO_TEXT,
  state: "absent",
  reason,
  poll_after_seconds: null,
});
export const withNarrative = (narrative: Partial<StrategyNarrative>): StrategyDetailResponse => ({
  ...captaincyExample,
  narrative: { ...captaincyExample.narrative, ...narrative },
});

/** INVENTED, as the backend's tests have it: league 9002, where one entry of three has no picks. */
export const partial9002: PartialInfo = {
  leagues: [{ league_id: 9002, n_entries: 2, expected_entries: 3, missing_entry_ids: [8002], missing_count: 1 }],
};

export const withItem = (id: string, item: Partial<StrategyListItem>): StrategyListResponse => ({
  ...listExample,
  strategies: listExample.strategies.map((row) => (row.strategy_id === id ? { ...row, ...item } : row)),
});

/** The list once leagues 9001 and 9002 have been ingested: one mini-league row each. */
export const listWithLeagues: StrategyListResponse = {
  ...listExample,
  leagues: leagueExample.leagues!,
  strategies: [
    ...listExample.strategies.slice(0, 5),
    ...[9001, 9002].map((league_id) => ({
      ...listExample.strategies[5]!,
      league_id,
      league_name: `Invented league ${league_id}`,
      href: `/api/v1/strategies/minileague?league_id=${league_id}`,
      verdict: leagueExample.verdict,
    })),
  ],
};

/** INVENTED: the league list, with the names of leagues 9001 to 9003. */
export const leagueNames = {
  body: {
    ...leaguesExample,
    leagues: [9001, 9002, 9003].map((league_id) => ({
      ...leaguesExample.leagues[0]!,
      league_id,
      name: `Invented league ${league_id}`,
    })),
  },
};

type Reply = Parameters<typeof mockApi>[0][string];

export function openStrategies(reply: Reply = { body: listExample }) {
  const fetchMock = mockApi({ "/strategies": reply });
  return { ...renderWithQueries(<StrategiesScreen />), fetchMock };
}

export async function showStrategies(body: StrategyListResponse = listExample) {
  const opened = openStrategies({ body });
  await opened.findByRole("heading", { level: 1, name: `Strategies for gameweek ${body.gameweek}` });
  return opened;
}

export function openStrategy(
  reply: Reply = { body: captaincyExample },
  id = "captaincy",
  leagueId: string | null = null,
  leagues: Reply = "unreachable",
) {
  const replies = { [`/strategies/${encodeURIComponent(id)}`]: reply, "/leagues": leagues };
  const fetchMock = mockApi(replies);
  return { ...renderWithQueries(<StrategyScreen id={id} leagueId={leagueId} />), fetchMock, replies };
}

export async function showStrategy(body: StrategyDetailResponse = captaincyExample, leagues?: Reply) {
  const opened = openStrategy({ body }, body.strategy_id, body.league && String(body.league.league_id), leagues);
  await opened.findByRole("heading", { level: 1, name: new RegExp(`^${body.title}.*, gameweek ${body.gameweek}$`) });
  return opened;
}
