import { LeagueScreen } from "@/components/leagues/league-screen";
import { LeaguesScreen } from "@/components/leagues/leagues-screen";
import type {
  DifferentialsResponse,
  LeagueItem,
  LeagueOverviewResponse,
  LeaguesResponse,
  PartialInfo,
  StaleInfo,
} from "@/lib/api";
import differentials from "./fixtures/league-differentials.json";
import overview from "./fixtures/league-overview.json";
import leagues from "./fixtures/leagues.json";
import { mockApi, renderWithQueries } from "./render";

/** The invented league 900, as the endpoints serve it. Every state below is derived from it. */
export const overviewExample = overview as unknown as LeagueOverviewResponse;
export const differentialsExample = differentials as unknown as DifferentialsResponse;
export const leaguesExample = leagues as unknown as LeaguesResponse;

/** metrics.md §7.5: a fifth entry whose picks could not be read. */
export const missingEntry: PartialInfo = {
  leagues: [{ league_id: 900, n_entries: 4, expected_entries: 5, missing_entry_ids: [105], missing_count: 1 }],
};
export const partialOverview: LeagueOverviewResponse = {
  ...overviewExample,
  status: "partial",
  partial: missingEntry,
  expected_entries: 5,
  missing_entry_ids: [105],
};

export const upstreamDown: StaleInfo = {
  reason: "upstream_down",
  since: "2026-11-29T19:51:10Z",
  age_seconds: 1840,
  last_error: null,
};

export const withLeague = (item: Partial<LeagueItem>, response: Partial<LeaguesResponse> = {}): LeaguesResponse => {
  const [first, ...rest] = leaguesExample.leagues;
  return { ...leaguesExample, ...response, leagues: [{ ...first!, ...item }, ...rest] };
};

type Reply = Parameters<typeof mockApi>[0][string];

interface LeagueView {
  view?: "radar" | "threat";
  gw?: string | null;
  overview?: Reply;
  differentials?: Reply;
  me?: Reply;
}

/** Opens the league screen on what the API answers. */
export function openLeague({
  view = "radar",
  gw = null,
  overview = { body: overviewExample },
  differentials = { body: differentialsExample },
  me = "unreachable",
}: LeagueView = {}) {
  const fetchMock = mockApi({ "/leagues/900/overview": overview, "/leagues/900/differentials": differentials, "/me": me });
  return { ...renderWithQueries(<LeagueScreen id="900" view={view} gw={gw} />), fetchMock };
}

export async function showLeague(options?: LeagueView) {
  const opened = openLeague(options);
  await opened.findByRole("heading", { level: 1, name: "Invented league 900" });
  return opened;
}

export function openLeagues(reply: Reply = { body: leaguesExample }) {
  const fetchMock = mockApi({ "/leagues": reply });
  return { ...renderWithQueries(<LeaguesScreen />), fetchMock };
}
