import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FixtureFact, ReportResponse, StaleInfo } from "@/lib/api";
import { afterFreeHit, GIVEN_BACK } from "@/test/free-hit";
import { apiError, mockApi, reads, renderWithQueries } from "@/test/render";
import { fact, reportExample, showReport, withPlayer } from "@/test/report";
import { ReportScreen } from "./report-screen";

const RAYA = 1;
const VUSKOVIC = 504;
const ROGERS = 40;
const TAVERNIER = 68;
const HAALAND = 411;
const TARKOWSKI = 229;

const player = (id: number, field: string) => fact(`/squad/players/${id}/${field}`);
const holding = (id: number, field: string) => fact(`/squad/holdings/${id}/${field}`);
const row = (name: string) => screen.getByRole("rowheader", { name: new RegExp(`^${name}`) }).closest("tr")!;
const { flags_by_kind: exampleKinds } = reportExample.counts;

describe("the head", () => {
  it("names the gameweek, the squad's date and when the facts were built", async () => {
    await showReport();
    expect(
      screen.getByText(reads("Squad as of the GW12 deadline. Transfers since then are not visible to DeltaXI.")),
    ).toBeVisible();
    expect(screen.getByText("Facts built 29 Nov, 19:51 UTC")).toBeVisible();
    expect(screen.queryByText(/played Free Hit|at the GW/)).not.toBeInTheDocument();
  });

  it("says after a Free Hit that this is the squad FPL gave back", async () => {
    await showReport(afterFreeHit(reportExample));
    expect(screen.getByText(reads(GIVEN_BACK))).toBeVisible();
    expect(screen.queryByText(/Squad as of/)).not.toBeInTheDocument();
  });
});

describe("the squad table", () => {
  it("lists the eleven, then the bench, in squad order", async () => {
    await showReport();
    const table = screen.getByRole("table", { name: /your squad/i });
    const expected = Object.values(reportExample.facts.players)
      .sort((a, b) => a.squad_slot - b.squad_slot)
      .map(({ web_name }) => web_name);
    const names = within(table)
      .getAllByRole("rowheader")
      .map((cell) => cell.textContent ?? "");
    const order = ["Starting XI", ...expected.slice(0, 11), "Bench", ...expected.slice(11)];
    expect(names).toHaveLength(order.length);
    names.forEach((name, i) => expect(name.startsWith(order[i]!)).toBe(true));
  });

  it("links each player to their own screen", async () => {
    await showReport();
    expect(within(row("Haaland")).getByRole("link", { name: "Haaland" })).toHaveAttribute("href", "/players/411");
  });

  it("keeps the gameweek of the address in those links", async () => {
    mockApi({ "/report": { body: reportExample } });
    renderWithQueries(<ReportScreen gw="13" />);
    expect(await screen.findByRole("link", { name: "Haaland" })).toHaveAttribute("href", "/players/411?gw=13");
  });

  it("heads every column", async () => {
    await showReport();
    const headers = screen.getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toHaveLength(14);
    expect(headers.every(Boolean)).toBe(true);
    expect(screen.getByRole("columnheader", { name: /GW13.*GW14.*GW15.*GW16.*GW17/ })).toBeInTheDocument();
  });

  it("shows FPL's facts for a player", async () => {
    await showReport();
    expect(player(VUSKOVIC, "position")).toHaveTextContent("DEF");
    expect(player(VUSKOVIC, "team_short_name")).toHaveTextContent("BHA");
    expect(player(VUSKOVIC, "status")).toHaveTextContent("Doubtful 75%");
    expect(player(VUSKOVIC, "news")).toHaveTextContent("Ankle injury - 75% chance of playing");
    expect(player(VUSKOVIC, "form")).toHaveTextContent("4.8");
    expect(player(VUSKOVIC, "ep_next")).toHaveTextContent("3.6");
    expect(player(VUSKOVIC, "selected_by_percent")).toHaveTextContent("12.1%");
    expect(player(VUSKOVIC, "next3_avg_fdr")).toHaveTextContent("3.00");
    expect(player(VUSKOVIC, "next5_avg_fdr")).toHaveTextContent("2.80");
    expect(player(VUSKOVIC, "net_transfers_event")).toHaveTextContent("−7,194");
  });

  it("shows what was paid, the price now, this gameweek's change and the sale price", async () => {
    await showReport();
    expect(holding(VUSKOVIC, "purchase_cost")).toHaveTextContent("£5.0m");
    expect(holding(VUSKOVIC, "purchase_source")).toHaveTextContent("GW1 start price");
    expect(player(VUSKOVIC, "now_cost")).toHaveTextContent("£5.4m");
    expect(player(VUSKOVIC, "cost_change_event")).toHaveTextContent("up 0.1");
    expect(player(TARKOWSKI, "cost_change_event")).toHaveTextContent("down 0.1");
    expect(player(RAYA, "cost_change_event").textContent).toBe("0.0");
    expect(holding(VUSKOVIC, "sell_cost")).toHaveTextContent("£5.2m");
  });

  it("names the gameweek of a transfer", async () => {
    await showReport(withPlayer(RAYA, {}, { purchase_source: "transfer", purchase_gameweek: 7 }));
    expect(holding(RAYA, "purchase_source")).toHaveTextContent("GW7 transfer");
  });

  it("says a purchase price is not published instead of showing a number", async () => {
    await showReport(
      withPlayer(
        RAYA,
        {},
        { purchase_source: "unknown", purchase_gameweek: 2, purchase_cost: null, sell_cost: null },
      ),
    );
    expect(holding(RAYA, "purchase_cost").textContent).toBe("not published by FPL");
    expect(holding(RAYA, "sell_cost").textContent).toBe("not published by FPL");
    expect(document.querySelector(`[data-fact="/squad/holdings/${RAYA}/purchase_source"]`)).toBeNull();
  });

  it("explains the sale price, which FPL does not publish", async () => {
    await showReport();
    await userEvent.click(
      within(screen.getByRole("table")).getByRole("button", { name: /Sells for, by DeltaXI/ }),
    );
    expect(await screen.findByRole("dialog")).toHaveTextContent(/FPL does not publish.*half of any rise/);
  });

  it("shows expected points FPL left out as missing", async () => {
    await showReport(withPlayer(RAYA, { ep_next: null, next3_avg_fdr: null }));
    expect(player(RAYA, "ep_next").textContent).toBe("–");
    expect(player(RAYA, "next3_avg_fdr").textContent).toBe("–");
  });

  it.each([
    ["i", 0, "Injured 0%"],
    ["s", 0, "Suspended 0%"],
    ["u", null, "Unavailable"],
    ["n", null, "Not in squad"],
    ["d", 50, "Doubtful 50%"],
    ["a", 100, "Available"],
    ["a", null, "Available"],
  ] as const)("words status %s with chance %s as %s", async (status, chance_of_playing_next_round, words) => {
    await showReport(withPlayer(RAYA, { status, chance_of_playing_next_round }));
    expect(player(RAYA, "status").textContent).toBe(words);
  });

  it("keeps the news of a player who is available", async () => {
    await showReport(withPlayer(VUSKOVIC, { status: "a", chance_of_playing_next_round: 100 }));
    expect(player(VUSKOVIC, "status").textContent).toBe("Available");
    expect(player(VUSKOVIC, "news")).toHaveTextContent("Ankle injury - 75% chance of playing");
  });

  it("marks captain, vice-captain and triple captain", async () => {
    const { unmount } = await showReport();
    expect(within(row("Haaland")).getByRole("img", { name: "Captain" })).toHaveTextContent("C");
    expect(within(row("Tavernier")).getByRole("img", { name: "Vice-captain" })).toHaveTextContent("V");
    expect(screen.getAllByRole("img", { name: /captain/i })).toHaveLength(2);
    unmount();
    await showReport(withPlayer(HAALAND, { multiplier: 3 }));
    expect(within(row("Haaland")).getByRole("img", { name: "Triple Captain" })).toHaveTextContent("TC");
  });
});

describe("the fixture run", () => {
  const run = (id: number) => player(id, "fixtures");
  const fixturesOf = (id: number) => reportExample.facts.players[id]!.fixtures;

  it("gives each fixture its opponent, venue and difficulty in words", async () => {
    await showReport();
    expect(run(RAYA)).toHaveTextContent("GW13: BRE away, difficulty 4.");
    expect(run(RAYA)).toHaveTextContent("GW15: BOU at home, difficulty 3.");
  });

  it("keeps the column of a blank gameweek", async () => {
    const fixtures = fixturesOf(RAYA).filter(({ gameweek }) => gameweek !== 14);
    const fixture_counts = { ...reportExample.facts.players[RAYA]!.fixture_counts, "14": 0 };
    await showReport(withPlayer(RAYA, { fixtures, fixture_counts }));
    expect(run(RAYA).children).toHaveLength(5);
    expect(run(RAYA).children[1]).toHaveTextContent("Blank");
    expect(run(RAYA).children[2]).toHaveTextContent("GW15: BOU at home");
  });

  it("splits the column of a double gameweek", async () => {
    const [first, second, ...rest] = fixturesOf(RAYA) as [FixtureFact, FixtureFact, ...FixtureFact[]];
    const fixtures = [first, { ...second, gameweek: 13 }, ...rest];
    await showReport(withPlayer(RAYA, { fixtures, fixture_counts: { "13": 2, "14": 0, "15": 1, "16": 1, "17": 1 } }));
    expect(run(RAYA).children).toHaveLength(5);
    expect(run(RAYA).children[0]).toHaveTextContent(/GW13: BRE away.*GW13: TOT away/);
  });

  it("draws no column after the last gameweek", async () => {
    const { facts } = reportExample;
    const players = Object.fromEntries(
      Object.entries(facts.players).map(([id, one]) => [
        id,
        {
          ...one,
          fixtures: one.fixtures.slice(0, 2).map((fixture, i) => ({ ...fixture, gameweek: 37 + i })),
          fixture_counts: { "37": 1, "38": 1 },
        },
      ]),
    );
    await showReport({ ...reportExample, gameweek: 37, facts: { ...facts, gameweek: 37, players } });
    expect(run(RAYA).children).toHaveLength(2);
    expect(screen.getByRole("columnheader", { name: /GW37.*GW38/ })).not.toHaveTextContent("GW39");
  });

  it("marks a tough run from the flag, never from the average", async () => {
    await showReport({
      ...reportExample,
      facts: {
        ...reportExample.facts,
        flags: reportExample.facts.flags.filter(({ element_id }) => element_id !== TAVERNIER),
      },
    });
    expect(run(ROGERS)).toHaveTextContent("Tough run flag");
    // The same average of 3.67, without the flag.
    expect(player(TAVERNIER, "next3_avg_fdr")).toHaveTextContent("3.67");
    expect(run(TAVERNIER)).not.toHaveTextContent("Tough run flag");
  });
});

describe("the flags", () => {
  it("counts them by kind and leaves out the kinds at zero", async () => {
    await showReport();
    const section = screen.getByRole("region", { name: "9 flags" });
    expect(within(section).getAllByRole("term").map((term) => term.textContent)).toEqual([
      "1 Injured",
      "1 Suspended",
      "2 Doubtful",
      "5 Tough run",
    ]);
  });

  it("gives the reason word for word and leads to the player's row", async () => {
    await showReport();
    const section = screen.getByRole("region", { name: "9 flags" });
    await userEvent.click(within(section).getByRole("button", { name: "Tarkowski" }));
    const popover = await screen.findByRole("dialog");
    expect(popover).toHaveTextContent(
      'Tarkowski (EVE) is suspended (FPL status s), chance of playing next round 0%, FPL news: "Suspended until 13 Dec".',
    );
    const link = within(popover).getByRole("link", { name: "See Tarkowski in your squad" });
    expect(link).toHaveAttribute("href", `#${row("Tarkowski").id}`);
    await userEvent.click(link);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(row("Tarkowski")).toHaveFocus();
  });

  it("names a flagged player who is missing from the facts by their FPL id", async () => {
    const { facts } = reportExample;
    const flags = facts.flags.map((flag) => (flag.element_id === TARKOWSKI ? { ...flag, element_id: 9999 } : flag));
    await showReport({ ...reportExample, facts: { ...facts, flags } });
    const section = screen.getByRole("region", { name: "9 flags" });
    expect(within(section).queryByRole("button", { name: "Tarkowski" })).not.toBeInTheDocument();
    await userEvent.click(within(section).getByRole("button", { name: "Player 9999" }));
    expect(await screen.findByRole("dialog", { name: "Why Player 9999 is flagged" })).toBeVisible();
  });

  it("says so when there are none", async () => {
    const none = Object.fromEntries(Object.keys(exampleKinds).map((kind) => [kind, 0])) as typeof exampleKinds;
    await showReport({
      ...reportExample,
      facts: { ...reportExample.facts, flags: [] },
      counts: { ...reportExample.counts, flags_total: 0, flags_by_kind: none },
    });
    expect(screen.getByRole("region", { name: "No flags" })).toHaveTextContent(
      "Everyone is available and nobody has a tough run.",
    );
  });
});

describe("the team", () => {
  it("shows bank, value, rank and the chips left", async () => {
    await showReport();
    expect(fact("/squad/bank")).toHaveTextContent("£0.5m");
    expect(fact("/squad/squad_value")).toHaveTextContent("£100.0m");
    expect(screen.getByText("Team value")).toHaveTextContent("Team value bank included");
    expect(fact("/squad/overall_rank")).toHaveTextContent("100,000");
    expect(within(fact("/squad/chips_available")).getAllByRole("listitem").map((chip) => chip.textContent)).toEqual([
      "Wildcard",
      "Free Hit",
      "Bench Boost",
      "Triple Captain",
    ]);
  });

  it("dates the bank and the value of a squad given back after a Free Hit", async () => {
    await showReport(afterFreeHit(reportExample));
    const label = (words: string) => screen.getByText(words, { selector: "dt" }).textContent;
    expect(label("In the bank")).toBe("In the bank at the GW11 deadline");
    expect(label("Team value")).toBe("Team value bank included, at the GW11 deadline");
    expect(label("Overall rank")).toBe("Overall rank");
    expect(screen.getByRole("table", { name: "Your squad as of the GW11 deadline" })).toBeVisible();
  });

  it("shows a missing rank as missing and no chips as none", async () => {
    const facts = { ...reportExample.facts, overall_rank: null, chips_available: [] };
    await showReport({ ...reportExample, facts });
    expect(fact("/squad/overall_rank").textContent).toBe("–");
    expect(fact("/squad/chips_available").textContent).toBe("None");
  });
});

describe("the state of the data", () => {
  afterEach(() => vi.useRealTimers());

  // The values of api.md §5.3; `last_error` is set only where the contract sets it.
  const stale = (reason: StaleInfo["reason"], last_error: string | null = null): ReportResponse => ({
    ...reportExample,
    status: "stale",
    stale: { reason, since: "2026-11-29T19:50:00Z", age_seconds: 3720, last_error },
  });

  it.each([
    [stale("upstream_down"), "FPL cannot be reached. You are looking at the last good data, from 29 Nov, 19:50 UTC, 1 h 2 min old."],
    [stale("refresh_failed", "FPL unavailable after 4 attempts"), "The last refresh failed. You are looking at data from 29 Nov, 19:50 UTC, 1 h 2 min old."],
    [stale("awaiting_ingest"), "The new gameweek has not been loaded yet. This is still GW12, from 29 Nov, 19:50 UTC."],
    [stale("refresh_overdue"), "This data has not been refreshed for over a day. It is from 29 Nov, 19:50 UTC."],
  ])("keeps the numbers under a stale banner (%#)", async (body, words) => {
    await showReport(body);
    expect(screen.getByText((_, element) => element?.tagName === "LI" && !!element.textContent?.includes(words))).toBeVisible();
    expect(player(RAYA, "form")).toHaveTextContent("3.5");
  });

  it("shows headings and column headers while it loads", () => {
    mockApi({ "/report": { body: reportExample } });
    renderWithQueries(<ReportScreen gw={null} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading the report");
    for (const name of ["Summary", "Flags", "Your team", "Your squad"]) {
      expect(screen.getByRole("heading", { level: 2, name })).toBeVisible();
    }
    expect(screen.getByRole("table")).toHaveAttribute("aria-busy", "true");
    expect(screen.getAllByRole("columnheader")).toHaveLength(14);
    expect(screen.queryByText(/£|%/)).not.toBeInTheDocument();
  });

  it.each([
    ["no_squad_yet", 404, { reason: "entry_not_ingested" }, "No squad to show yet"],
    ["season_complete", 404, { gameweek: 38 }, "The season is over"],
    ["no_report", 404, { gameweek: 3 }, "No report was stored for gameweek 3"],
    ["data_not_ready", 503, { what: "report for gameweek 13" }, "Your report is being built"],
    ["data_incomplete", 503, { missing: "fixtures of gameweek 14" }, "FPL data is missing a piece"],
    ["db_unavailable", 503, {}, "DeltaXI could not load this page"],
    ["internal_error", 500, {}, "DeltaXI could not load this page"],
    ["validation_error", 422, {}, "This address is not valid"],
  ])("replaces the body on %s", async (code, status, details, title) => {
    mockApi({ "/report": { status, body: apiError(code, details) } });
    renderWithQueries(<ReportScreen gw={null} />);
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("asks again after Retry-After while the report is being built, and not before", async () => {
    vi.useFakeTimers();
    const replies: Parameters<typeof mockApi>[0] = {
      "/report": { status: 503, body: apiError("data_not_ready"), headers: { "Retry-After": "10" } },
    };
    const fetchMock = mockApi(replies);
    const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    renderWithQueries(<ReportScreen gw={null} />);
    await wait(100);
    expect(screen.getByRole("heading", { level: 1, name: "Your report is being built" })).toBeVisible();
    replies["/report"] = { body: reportExample };
    await wait(9_800);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await wait(300);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("heading", { level: 1, name: "Gameweek 13 report" })).toBeVisible();
  });

  it("offers another try when the API does not answer", async () => {
    const replies: Parameters<typeof mockApi>[0] = {};
    mockApi(replies);
    renderWithQueries(<ReportScreen gw={null} />);
    const retry = await screen.findByRole("button", { name: "Try again" });
    replies["/report"] = { body: reportExample };
    await userEvent.click(retry);
    expect(await screen.findByRole("heading", { level: 1, name: "Gameweek 13 report" })).toBeVisible();
  });

  it("asks for the gameweek in the address", async () => {
    const fetchMock = mockApi({ "/report": { body: reportExample } });
    renderWithQueries(<ReportScreen gw="13" />);
    await screen.findByRole("table", { name: /your squad/i });
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/api\/v1\/report\?gw=13$/);
  });
});

it("shows every fact a flag cites", async () => {
  await showReport();
  const cited = reportExample.facts.flags.flatMap(({ fact_refs }) => fact_refs);
  for (const pointer of cited) expect(fact(`/squad${pointer}`)).toBeInTheDocument();
});
