import { ReportScreen } from "@/components/report/report-screen";
import type { HoldingFacts, NarrativeReason, PlayerFacts, ReportNarrative, ReportResponse } from "@/lib/api";
import example from "./fixtures/report.json";
import { mockApi, renderWithQueries } from "./render";

/** The worked example, as the endpoint serves it. Every state below is derived from it. */
export const reportExample = example as unknown as ReportResponse;

const NO_TEXT = {
  generated_at: null,
  model: null,
  carried_from_generated_at: null,
  sentences: null,
} satisfies Partial<ReportNarrative>;

export const generating: ReportNarrative = { ...NO_TEXT, state: "generating", reason: null, poll_after_seconds: 5 };
export const absent = (reason: NarrativeReason): ReportNarrative => ({
  ...NO_TEXT,
  state: "absent",
  reason,
  poll_after_seconds: null,
});

export const withNarrative = (narrative: Partial<ReportNarrative>): ReportResponse => ({
  ...reportExample,
  narrative: { ...reportExample.narrative, ...narrative },
});

export function withPlayer(id: number, player: Partial<PlayerFacts>, holding: Partial<HoldingFacts> = {}) {
  const { facts } = reportExample;
  return {
    ...reportExample,
    facts: {
      ...facts,
      players: { ...facts.players, [id]: { ...facts.players[id], ...player } },
      holdings: { ...facts.holdings, [id]: { ...facts.holdings[id], ...holding } },
    },
  } as ReportResponse;
}

export async function showReport(body: ReportResponse = reportExample) {
  const fetchMock = mockApi({ "/report": { body } });
  const view = renderWithQueries(<ReportScreen gw={null} />);
  await view.findByRole("heading", { level: 1, name: `Gameweek ${body.gameweek} report` });
  return { ...view, fetchMock };
}

/** The element that shows one fact, found the way a cited fact is found. */
export function fact(pointer: string) {
  const element = document.querySelector<HTMLElement>(`[data-fact~="${pointer}"]`);
  if (!element) throw new Error(`nothing on screen shows ${pointer}`);
  return element;
}
