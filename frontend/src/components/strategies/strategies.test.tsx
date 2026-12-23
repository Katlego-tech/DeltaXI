import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { VerdictOutcome } from "@/lib/api";
import { upstreamDown } from "@/test/leagues";
import { afterFreeHit, GIVEN_BACK } from "@/test/free-hit";
import { apiError, reads } from "@/test/render";
import { listExample, listWithLeagues, openStrategies, partial9002, showStrategies, withItem } from "@/test/strategies";

const items = () => within(screen.getByRole("list", { name: "Strategies" })).getAllByRole("listitem");
const item = (name: string) => screen.getByRole("heading", { level: 2, name }).closest("li")!;
const side = () => screen.getByRole("region", { name: "Leagues used" });

describe("the head", () => {
  it("names the gameweek, the squad it is for and when it was checked", async () => {
    await showStrategies();
    expect(
      screen.getByText(reads("Squad as of the GW12 deadline. Transfers since then are not visible to DeltaXI.")),
    ).toBeVisible();
    expect(screen.getByText("Checked 29 Nov, 19:52 UTC")).toBeVisible();
    expect(screen.queryByText(/played Free Hit/)).not.toBeInTheDocument();
  });

  it("says after a Free Hit that this is the squad FPL gave back", async () => {
    await showStrategies(afterFreeHit(listExample));
    expect(screen.getByText(reads(GIVEN_BACK))).toBeVisible();
    expect(screen.queryByText(/Squad as of/)).not.toBeInTheDocument();
  });
});

describe("the list", () => {
  it("keeps the API's order", async () => {
    const { unmount } = await showStrategies();
    const titles = listExample.strategies.map(({ title }) => title);
    const shown = () => items().map((row) => within(row).getByRole("heading").textContent);
    expect(shown()).toEqual(titles);
    unmount();
    await showStrategies({ ...listExample, strategies: [...listExample.strategies].reverse() });
    expect(shown()).toEqual([...titles].reverse());
  });

  it("prints every verdict as the backend wrote it", async () => {
    await showStrategies();
    for (const { title, verdict } of listExample.strategies) {
      expect(within(item(title)).getByText(verdict!.summary)).toBeVisible();
    }
  });

  it.each<[VerdictOutcome, string, string]>([
    ["on_track", "On track", "bg-mine-soft text-mine"],
    ["consider_action", "Consider action", "bg-foreground text-card"],
    ["not_applicable", "Not applicable", "bg-secondary"],
    ["needs_league_data", "Needs league data", "bg-notice-soft text-notice"],
  ])("says %s in words and in its own colour", async (outcome, words, colours) => {
    const { verdict } = listExample.strategies[3]!;
    await showStrategies(withItem("captaincy", { verdict: { ...verdict!, outcome } }));
    const pill = within(item("Captaincy")).getByText(words);
    expect(pill).toHaveClass(...colours.split(" "));
    const others = ["bg-mine-soft", "bg-foreground", "bg-secondary", "bg-notice-soft"].filter((c) => !colours.includes(c));
    for (const other of others) expect(pill).not.toHaveClass(other);
  });

  it("opens each strategy on this site, not on the API", async () => {
    await showStrategies();
    const links = items().map((row) => within(row).getByRole("link").getAttribute("href"));
    expect(links).toEqual([
      "/strategies/template",
      "/strategies/differentials",
      "/strategies/fixture_swings",
      "/strategies/captaincy",
      "/strategies/chips",
      "/strategies/minileague",
    ]);
  });

  it("has a row for each league, named and linked with its id", async () => {
    await showStrategies(listWithLeagues);
    expect(items()).toHaveLength(7);
    const links = within(screen.getByRole("list", { name: "Strategies" })).getAllByRole("link", { name: /Mini-league/ });
    expect(links.map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Mini-league tactics Invented league 9001", "/strategies/minileague?league_id=9001"],
      ["Mini-league tactics Invented league 9002", "/strategies/minileague?league_id=9002"],
    ]);
  });

  it("shows what could not be worked out without a verdict or a link", async () => {
    const unavailable_reason = "no result stored for strategy chips for gameweek 13";
    await showStrategies(
      withItem("chips", { available: false, unavailable_reason, verdict: null, facts_hash: null, generated_at: null }),
    );
    const row = item("Chip timing");
    expect(row).toHaveTextContent(`Chip timing Not worked out this time ${unavailable_reason}`);
    expect(within(row).getByText(unavailable_reason)).toHaveClass("text-small");
    expect(within(row).queryByRole("link")).not.toBeInTheDocument();
    expect(row).not.toHaveTextContent(/On track|Consider action|Not applicable|Needs league data/);
  });

  it("names a league in a verdict that gives its id", async () => {
    await showStrategies(listWithLeagues);
    const row = item("Mini-league tactics Invented league 9001");
    expect(row).toHaveTextContent("behind the leader of Invented league 9001 with 26 gameweeks left");
    expect(row).not.toHaveTextContent("of league 9001");
  });

  it("keeps the row of a strategy that needs a league", async () => {
    await showStrategies();
    const row = item("Mini-league tactics");
    expect(within(row).getByText("Needs league data")).toBeVisible();
    expect(row).toHaveTextContent("none of your private leagues has been analysed yet");
  });
});

describe("the leagues used", () => {
  it("says when there is none, and why each league was skipped", async () => {
    await showStrategies();
    expect(side()).toHaveTextContent("No private league has been analysed yet, so league tactics cannot run.");
    expect(within(side()).getAllByRole("listitem").map((row) => row.textContent)).toEqual([
      "Invented large league skipped — 215 entries exceeds the cap of 100",
      "Invented public league skipped — public league",
    ]);
    expect(within(side()).getByRole("link", { name: "See all your leagues" })).toHaveAttribute("href", "/leagues");
  });

  it("counts and links the analysed ones", async () => {
    await showStrategies(listWithLeagues);
    expect(side()).toHaveTextContent("2 private leagues analysed");
    expect(within(side()).getByRole("link", { name: "Invented league 9001" })).toHaveAttribute("href", "/leagues/9001");
  });

  it("does not count a league that has no data yet", async () => {
    const [first, second] = listWithLeagues.leagues.leagues;
    const leagues = { ...listWithLeagues.leagues, leagues: [first!, { ...second!, analysed: false }] };
    const { unmount } = await showStrategies({ ...listWithLeagues, leagues });
    expect(side()).toHaveTextContent("1 private league analysed");
    expect(side()).toHaveTextContent("Invented league 9002 Not analysed for GW12 yet");
    expect(within(side()).queryByRole("link", { name: "Invented league 9002" })).not.toBeInTheDocument();
    unmount();
    await showStrategies({
      ...listWithLeagues,
      leagues: { ...leagues, leagues: leagues.leagues.map((league) => ({ ...league, analysed: false })) },
    });
    expect(side()).toHaveTextContent("No private league has been analysed yet");
  });

  it("names the gameweek in its links while the data is stale", async () => {
    await showStrategies({ ...listWithLeagues, status: "stale", stale: upstreamDown });
    expect(within(side()).getByRole("link", { name: "Invented league 9001" })).toHaveAttribute(
      "href",
      "/leagues/9001?gw=12",
    );
  });
});

describe("the condition of the data", () => {
  it("shows no banner for complete data", async () => {
    await showStrategies();
    expect(screen.queryByText(/cannot be reached|incomplete|entries$/)).not.toBeInTheDocument();
  });

  it("says what a partial league is computed over, on the page and beside each pill it touches", async () => {
    const rows = listWithLeagues.strategies.map((row) =>
      row.strategy_id === "template" || row.league_id === 9002
        ? { ...row, status: "partial" as const, partial: partial9002 }
        : row,
    );
    await showStrategies({ ...listWithLeagues, status: "partial", partial: partial9002, strategies: rows });
    expect(screen.getByText("Invented league 9002 is incomplete.").closest("li")).toHaveTextContent(
      "Computed over 2 of 3 entries. 1 entry is missing: 8002.",
    );
    expect(within(item("Mini-league tactics Invented league 9002")).getByText("2 of 3 entries")).toHaveClass("text-notice");
    expect(within(item("Template players")).getByText("Invented league 9002: 2 of 3 entries")).toBeVisible();
    expect(item("Mini-league tactics Invented league 9001")).not.toHaveTextContent("2 of 3 entries");
    expect(item("Captaincy")).not.toHaveTextContent("2 of 3 entries");
  });

  it("dates stale data by the squad's gameweek", async () => {
    await showStrategies({ ...listExample, status: "stale", stale: { ...upstreamDown, reason: "awaiting_ingest" } });
    expect(screen.getByText("The new gameweek has not been loaded yet.").closest("li")).toHaveTextContent(
      "This is still GW12",
    );
  });

  it("shows six empty rows while it loads", () => {
    openStrategies();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the strategies");
    expect(document.querySelectorAll("[data-placeholder]")).toHaveLength(6);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it.each([
    [404, "no_squad_yet", { reason: "entry_not_ingested" }, "No squad to show yet", /The strategies appear here/],
    [404, "season_complete", { gameweek: 38 }, "The season is over", /no next gameweek/],
    [503, "data_not_ready", { what: "x" }, "Your strategies are being built", /tries again in 10 seconds/],
  ])("answers %i %s in words", async (status, code, details, title, body) => {
    openStrategies({ status, body: apiError(code, details), headers: { "Retry-After": "10" } });
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.getByText(body)).toBeVisible();
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });

  it.each([
    ["db_unavailable", { status: 503, body: apiError("db_unavailable") }],
    ["internal_error", { status: 500, body: apiError("internal_error") }],
    ["no answer", "unreachable" as const],
  ])("offers another try after %s", async (_, reply) => {
    openStrategies(reply);
    expect(await screen.findByRole("heading", { level: 1, name: "DeltaXI could not load this page" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });
});
