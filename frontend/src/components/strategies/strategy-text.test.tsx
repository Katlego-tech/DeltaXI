import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { StrategyDetailResponse } from "@/lib/api";
import { afterFreeHit } from "@/test/free-hit";
import { apiError } from "@/test/render";
import { fact } from "@/test/report";
import {
  absent,
  captaincyExample,
  chipsExample,
  differentialsExample,
  generating,
  leagueExample,
  needsLeagueExample,
  openStrategy,
  showStrategy,
  swingsExample,
  templateExample,
  withFacts,
  withNarrative,
} from "@/test/strategies";

const meaning = () => screen.getByRole("region", { name: "What it means for you" });
const theory = () => screen.queryByRole("region", { name: "How captaincy works" });
const { explanation, application } = captaincyExample.narrative;
const cited = () => [...document.querySelectorAll("[data-cited]")];
const at = "/strategies/captaincy/facts";

describe("a written explanation", () => {
  it("prints both parts as they came, and who wrote them when", async () => {
    await showStrategy();
    const shown = (region: HTMLElement) =>
      within(region).getAllByRole("listitem").map((item) => item.querySelector("span")!.textContent);
    expect(shown(meaning())).toEqual(application!.map(({ text }) => text));
    expect(shown(theory()!)).toEqual(explanation!.map(({ text }) => text));
    expect(theory()).not.toHaveTextContent("General advice");
    expect(
      screen.getByText("Written by Claude (claude-opus-5-5) from the facts on this page, 29 Nov, 19:54 UTC"),
    ).toBeVisible();
  });

  it("dates a carried text by its writing and its last check", async () => {
    await showStrategy(
      withNarrative({
        state: "carried",
        carried_from_generated_at: "2026-11-29T19:54:40Z",
        generated_at: "2026-11-29T21:10:00Z",
      }),
    );
    expect(
      screen.getByText("Written by Claude (claude-opus-5-5) 29 Nov, 19:54 UTC, still true at 29 Nov, 21:10 UTC"),
    ).toBeVisible();
  });

  it("prints markup in a sentence as text", async () => {
    const text = 'Haaland <img src="x" alt="planted"> **leads**.';
    await showStrategy(withNarrative({ application: [{ ...application![0]!, text }] }));
    expect(within(meaning()).getByText(text)).toBeVisible();
    expect(screen.queryByAltText("planted")).not.toBeInTheDocument();
  });
});

describe("cited facts", () => {
  const cite = async (...fact_refs: string[]) => {
    await showStrategy(withNarrative({ application: [{ ...application![0]!, fact_refs }] }));
    await userEvent.click(within(meaning()).getByRole("button"));
  };

  it("marks the values of the sentence that is open", async () => {
    await showStrategy();
    const [first, second] = within(meaning()).getAllByRole("button");
    expect(first).toHaveAccessibleName("Show 5 facts");
    await userEvent.click(second!);
    expect(second).toHaveAccessibleName("Hide facts");
    expect(cited()).toEqual(
      ["web_name", "ep_next", "selected_by_percent"].map((field) => fact(`${at}/options/0/${field}`)),
    );
    await userEvent.click(first!);
    expect(cited().map((element) => element.textContent)).toEqual(expect.arrayContaining(["Haaland", "8", "11", "3.8"]));
    expect(cited()).not.toContain(fact(`${at}/options/0/web_name`));
    expect(cited()).toContain(fact(`${at}/squad_from_gameweek`));
    expect(within(meaning()).getAllByRole("listitem")).toHaveLength(application!.length);
  });

  it("marks the two gameweeks of the head, which Claude cites without the strategy's own path", async () => {
    await cite("/gameweek", "/squad_as_of_gameweek");
    const head = screen.getByRole("heading", { level: 1 }).parentElement!;
    expect(cited().filter((element) => head.contains(element)).map((element) => element.textContent)).toEqual(["13", "GW12"]);
    expect(within(meaning()).getAllByRole("listitem")).toHaveLength(1);
  });

  it("marks both gameweeks of the squad after a Free Hit", async () => {
    await showStrategy(
      afterFreeHit(
        withNarrative({ application: [{ ...application![0]!, fact_refs: ["/squad_as_of_gameweek", "/squad_from_gameweek"] }] }),
      ),
    );
    await userEvent.click(within(meaning()).getByRole("button"));
    expect(cited().map((element) => element.textContent)).toEqual(["GW12", "GW11"]);
    expect(within(meaning()).getAllByRole("listitem")).toHaveLength(1);
  });

  it("finds my captain's values in the captain's row", async () => {
    await cite(`${at}/captain/rank`, `${at}/captain/ep_next`);
    const row = screen.getByRole("link", { name: "Haaland" }).closest("tr")!;
    expect(cited()).toHaveLength(2);
    for (const element of cited()) expect(row).toContainElement(element as HTMLElement);
  });

  it("finds the verdict and the squad's fixtures", async () => {
    await cite("/strategies/captaincy/verdict/summary", "/squad/players/411/fixtures/0/fdr");
    expect(cited()[0]).toHaveTextContent(captaincyExample.verdict.summary);
    expect(cited()[1]).toBe(fact("/squad/players/411/fixtures/0/fdr"));
  });

  it("lists by name a value that is nowhere on the screen", async () => {
    await cite("/squad/players/411/net_transfers_event", `${at}/options/0/squad_slot`, "/squad/players/411/fixtures/3/fdr");
    expect(cited()).toHaveLength(0);
    expect(within(meaning()).getAllByRole("listitem").slice(1).map((item) => item.textContent)).toEqual([
      "Haaland, net transfers event: 790",
      "Alysson, squad slot: 7",
      "Haaland, fixtures 3 fdr: 2",
    ]);
  });

  it.each([
    `${at}/options/99/ep_next`,
    `${at}/options/length`,
    `${at}/captain/rank/x`,
    "/strategies/template/facts/pool_size",
    "/squad/players/411/constructor",
  ])("says that %s does not resolve, and marks nothing for it", async (pointer) => {
    await cite(pointer);
    expect(cited()).toHaveLength(0);
    expect(within(meaning()).getByText(`Not found in the facts: ${pointer}`)).toBeVisible();
  });

  it("tells a missing value from a missing place", async () => {
    await cite(`${at}/captain/ineligible_reason`);
    expect(meaning()).toHaveTextContent("Haaland, ineligible reason: –");
    expect(meaning()).not.toHaveTextContent("Not found");
  });
});

describe("facts of every strategy", () => {
  /** Opens one sentence that cites these, and gives what is listed under it as not on the screen. */
  async function openCiting(body: StrategyDetailResponse, refs: string[]) {
    const fact_refs = refs.map((ref) => `/strategies/${body.strategy_id}/facts${ref}`);
    const sentence = { ...application![0]!, fact_refs };
    await showStrategy({ ...body, narrative: { ...captaincyExample.narrative, application: [sentence] } });
    await userEvent.click(within(meaning()).getByRole("button"));
    return within(meaning()).getAllByRole("listitem").slice(1).map((item) => item.textContent);
  }
  const texts = () => cited().map((element) => element.textContent);

  /** INVENTED: league 9001 with one entry of three missing. */
  const partialLeague = withFacts(leagueExample, { league_status: "partial", n_entries: 2, expected_entries: 3 });
  const league = {
    league_id: 9002, league_status: "partial" as const, n_entries: 2, expected_entries: 3, threshold: "30.0",
    pool_size: 12, owned_count: 12, lacking_count: 0, lacking: [], rival_free_hits: null,
  };
  const templateLeague = withFacts(templateExample, { leagues: [league] });

  it("names a league in both of Claude's parts, and still marks what a sentence cites", async () => {
    // INVENTED sentences.
    const specific = { text: "In league 9001 you are 40 points behind.", kind: "specific" as const, fact_refs: ["/strategies/minileague/facts/gap"] };
    const general = { text: "League 9001 rewards patience.", kind: "general" as const, fact_refs: [] };
    await showStrategy({
      ...leagueExample,
      narrative: { ...captaincyExample.narrative, application: [specific], explanation: [general] },
    });
    expect(within(meaning()).getByText("In Invented league 9001 you are 40 points behind.")).toBeVisible();
    expect(screen.getByText("Invented league 9001 rewards patience.")).toBeVisible();
    await userEvent.click(within(meaning()).getByRole("button", { name: "Show 1 fact" }));
    expect(texts()).toEqual(["40"]);
    expect(within(meaning()).getByRole("button", { name: "Hide facts" })).toBeVisible();
  });

  it("marks the entry counts of a partial league", async () => {
    expect(await openCiting(partialLeague, ["/n_entries", "/expected_entries", "/squad_as_of_gameweek"])).toEqual([]);
    expect(texts()).toEqual(expect.arrayContaining(["2", "3", "GW12"]));
  });

  it("marks the counts and threshold of a league's template, a count of none included", async () => {
    const refs = ["n_entries", "expected_entries", "threshold", "lacking_count"].map((field) => `/leagues/0/${field}`);
    expect(await openCiting(templateLeague, refs)).toEqual([]);
    expect(texts()).toEqual(["30.0%", "2", "3", "none"]);
  });

  // What the backend cites and the screen does not show is listed by name; everything else is marked.
  it.each<[string, StrategyDetailResponse, string[]]>([
    ["captaincy", captaincyExample, ["Haaland, ineligible reason: –"]],
    ["template players", templateExample, []],
    ["differentials", differentialsExample, []],
    ["fixture swings", swingsExample, ["swings count: 1"]],
    ["chips", chipsExample, []],
    ["a mini-league", leagueExample, ["league id: 9001", "lead over second: –"]],
    ["league data that is missing", needsLeagueExample, ["missing 0: league"]],
  ])("shows what the verdict cites: %s", async (_, body, listed) => {
    expect(await openCiting(body, body.verdict.fact_refs)).toEqual(listed);
  });

  it.each<[string, StrategyDetailResponse]>([
    ["captaincy", captaincyExample],
    ["template players", templateExample],
    ["chips", chipsExample],
    ["a mini-league", leagueExample],
  ])("marks the gameweeks in the head: %s", async (_, body) => {
    expect(await openCiting(body, ["/gameweek", "/squad_as_of_gameweek"])).toEqual([]);
    const head = screen.getByRole("heading", { level: 1 }).parentElement!;
    expect(cited().filter((element) => head.contains(element)).map((element) => element.textContent)).toEqual(["13", "GW12"]);
  });

  it("marks the figures of an empty block", async () => {
    const none = withFacts(chipsExample, { chips_count: 0, chips_available: [], scan_through_gameweek: null });
    expect(await openCiting(none, ["/chips_count", "/gameweek"])).toEqual([]);
    expect(texts()).toEqual(expect.arrayContaining(["no chips", "13"]));
  });

  it.each<[string, StrategyDetailResponse, string]>([
    ["template players", withFacts(templateExample, { pool_size: 0, owned_count: 0, lacking_count: 0, owned: [], lacking: [] }), "25.0%"],
    ["differentials", withFacts(differentialsExample, { players: [], count: 0 }), "5.0%"],
    ["fixture swings", withFacts(swingsExample, { swings: [], swings_count: 0, right_side: [], wrong_side: [] }), "1.0"],
  ])("marks the threshold of an empty block: %s", async (_, body, threshold) => {
    expect(await openCiting(body, ["/threshold"])).toEqual([]);
    expect(texts()).toContain(threshold);
  });

  it("marks the league of a captain option's column and row", async () => {
    const leagues = [{ league_id: 9002, league_status: "partial" as const, ml_own_pct: "50.00", ml_eo_pct: "50.00" }];
    const options = captaincyExample.facts.options.map((option) => ({ ...option, leagues }));
    const body = withFacts(captaincyExample, { options });
    expect(await openCiting(body, ["/options/3/leagues/0/league_id", "/options/3/leagues/0/league_status"])).toEqual([]);
    const header = screen.getByRole("columnheader", { name: /League 9002/ });
    expect(cited().filter((element) => header.contains(element)).map((element) => element.textContent)).toEqual(["League 9002", "partial"]);
  });

  it("marks my players in a special gameweek", async () => {
    // INVENTED: a double gameweek for Haaland's team.
    const special = { gameweek: 16, kind: "double" as const, team_short_names: ["MCI"], squad_player_ids: [411], squad_player_count: 1 };
    const body = withFacts(chipsExample, { special_gameweeks: [special] });
    expect(await openCiting(body, ["/special_gameweeks/0/squad_player_ids/0"])).toEqual([]);
    expect(texts()).toEqual(["Haaland"]);
  });
});

describe("no written explanation", () => {
  it.each([
    ["no_key", "No explanation: no Anthropic key is set. Add one to the backend settings to get written explanations. Everything else on this page works without it."],
    ["api_error", "No explanation: Claude could not be reached. DeltaXI can try again in about 10 minutes."],
    ["refused", "No explanation: Claude declined to write one for these facts."],
    ["rejected_grounding", "No explanation: the text did not match the facts, so it was thrown away."],
    ["ceiling_reached", "No explanation: this gameweek’s spending limit for explanations is reached."],
    ["not_requested", "No explanation was asked for."],
  ] as const)("says why for %s and keeps the facts", async (reason, words) => {
    await showStrategy(withNarrative(absent(reason)));
    expect(within(meaning()).getByText(words)).toBeVisible();
    expect(theory()).not.toBeInTheDocument();
    expect(screen.queryByText(/Written by Claude/)).not.toBeInTheDocument();
    expect(fact(`${at}/options/0/ep_next`)).toHaveTextContent("7.0");
  });

  it("does so for a strategy without a mockup too", async () => {
    await showStrategy({ ...chipsExample, narrative: absent("no_key") });
    expect(meaning()).toHaveTextContent("No explanation: no Anthropic key is set.");
  });
});

describe("an explanation being written", () => {
  afterEach(() => vi.useRealTimers());

  async function startPolling() {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const opened = openStrategy({ body: withNarrative(generating) });
    await screen.findByText("Claude is writing the explanation. The facts on this page are complete.");
    const answer = (body: StrategyDetailResponse) => void (opened.replies["/strategies/captaincy"] = { body });
    return { ...opened, answer };
  }
  /** The strategy's addresses asked for; the league names are another request. */
  const asked = ({ mock }: ReturnType<typeof openStrategy>["fetchMock"]) =>
    mock.calls.map(([input]) => String(input)).filter((url) => url.includes("/strategies/"));
  const wait = (seconds: number) => act(() => vi.advanceTimersByTimeAsync(seconds * 1000));

  it("asks for the same address again after the seconds the API names, until the text is there", async () => {
    const { fetchMock, answer } = await startPolling();
    expect(fact(`${at}/options/0/ep_next`)).toHaveTextContent("7.0");
    await wait(4);
    expect(asked(fetchMock)).toHaveLength(1);
    answer(captaincyExample);
    await wait(2);
    expect(within(meaning()).getByText(application![0]!.text)).toBeVisible();
    await wait(30);
    expect(asked(fetchMock)).toHaveLength(2);
    expect(asked(fetchMock)[1]).toBe(asked(fetchMock)[0]);
  });

  it("stops when the reader leaves", async () => {
    const { fetchMock, unmount } = await startPolling();
    await wait(6);
    expect(asked(fetchMock)).toHaveLength(2);
    unmount();
    await wait(60);
    expect(asked(fetchMock)).toHaveLength(2);
  });

  it("replaces the whole screen when a poll brings other facts", async () => {
    const { answer } = await startPolling();
    const { facts } = captaincyExample;
    const options = facts.options.map((option, i) => (i === 0 ? { ...option, ep_next: "9.9" } : option));
    answer({ ...captaincyExample, facts_hash: "0".repeat(64), facts: { ...facts, options } });
    await wait(6);
    expect(fact(`${at}/options/0/ep_next`)).toHaveTextContent("9.9");
  });

  it("keeps the facts and goes on asking when a poll fails", async () => {
    const { replies, answer } = await startPolling();
    replies["/strategies/captaincy"] = { status: 503, body: apiError("data_not_ready", { what: "x" }) };
    await wait(6);
    expect(fact(`${at}/options/0/ep_next`)).toHaveTextContent("7.0");
    answer(captaincyExample);
    await wait(6);
    expect(within(meaning()).getByText(application![0]!.text)).toBeVisible();
  });

  it("stops after 60 polls until asked to check again, which keeps the focus", async () => {
    const { fetchMock, answer } = await startPolling();
    await wait(330);
    expect(asked(fetchMock)).toHaveLength(61);
    expect(within(meaning()).getByText("The explanation is still being written.")).toBeVisible();
    await wait(60);
    expect(asked(fetchMock)).toHaveLength(61);
    answer(captaincyExample);
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(
      screen.getByRole("button", { name: "Check again" }),
    );
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "What it means for you" }));
    expect(await within(meaning()).findByText(application![0]!.text)).toBeVisible();
    expect(asked(fetchMock)).toHaveLength(62);
  });
});
