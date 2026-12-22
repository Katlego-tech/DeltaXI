import { SquadComparison } from "@/components/squad/squad-comparison";
import type { ComparedPick, MeResponse, RivalSquadResponse } from "@/lib/api";
import example from "./fixtures/league-entry-squad.json";
import { mockApi, renderWithQueries } from "./render";

/** Entries A (me) and B of the invented league 900, as the endpoint serves them. Every state is derived from it. */
export const squadExample = example as unknown as RivalSquadResponse;

const change = (picks: ComparedPick[], name: string, to: Partial<ComparedPick>) =>
  picks.map((pick) => (pick.web_name === name ? { ...pick, ...to } : pick));

export const withMyPick = (name: string, to: Partial<ComparedPick>): RivalSquadResponse => ({
  ...squadExample,
  my_picks: change(squadExample.my_picks, name, to),
});
export const withRivalPick = (name: string, to: Partial<ComparedPick>): RivalSquadResponse => ({
  ...squadExample,
  rival_picks: change(squadExample.rival_picks, name, to),
});

/** The same two squads, seen by the other manager. */
export const swapped: RivalSquadResponse = {
  ...squadExample,
  me: squadExample.rival,
  rival: squadExample.me,
  my_picks: squadExample.rival_picks,
  rival_picks: squadExample.my_picks,
};

const alone = (picks: ComparedPick[]) => picks.map((pick) => ({ ...pick, shared: false }));
export const nothingShared: RivalSquadResponse = {
  ...squadExample,
  my_picks: alone(squadExample.my_picks),
  rival_picks: alone(squadExample.rival_picks),
  shared_element_ids: [],
};

export function openSquads(
  reply: Parameters<typeof mockApi>[0][string] = { body: squadExample },
  gw: string | null = null,
  me?: MeResponse,
) {
  const fetchMock = mockApi({ "/leagues/900/entries/102/squad": reply, "/me": me ? { body: me } : "unreachable" });
  return { ...renderWithQueries(<SquadComparison id="900" entryId="102" gw={gw} />), fetchMock };
}

export async function showSquads(body: RivalSquadResponse = squadExample, gw: string | null = null, me?: MeResponse) {
  const opened = openSquads({ body }, gw, me);
  await opened.findByRole("heading", { level: 1, name: `You and ${body.rival.entry_name}` });
  return opened;
}
