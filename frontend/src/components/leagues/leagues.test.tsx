import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { LeagueItem, LeagueRun } from "@/lib/api";
import { apiError } from "@/test/render";
import { leaguesExample, missingEntry, openLeagues, upstreamDown, withLeague } from "@/test/leagues";

const table = () => screen.getByRole("table", { name: /your leagues/i });
const loaded = () => screen.findByText(/^Private leagues of up to/);
const row = (name: string) => within(table()).getByRole("rowheader", { name }).closest("tr")!;

const failedRun = (gameweek: number | null): LeagueRun => ({
  ...leaguesExample.leagues[0]!.last_run!,
  status: "failed",
  gameweek,
  error: "HTTP 503",
});

describe("the league list", () => {
  it("says which leagues are analysed and for which gameweek", async () => {
    openLeagues();
    expect(await loaded()).toHaveTextContent(
      "Private leagues of up to 100 entries are analysed after each deadline. Standings as of GW12.",
    );
    expect(screen.getByText("Checked 29 Nov, 19:49 UTC")).toBeVisible();
  });

  it("keeps the API's order", async () => {
    openLeagues({ body: { ...leaguesExample, leagues: [...leaguesExample.leagues].reverse() } });
    await loaded();
    const names = within(table()).getAllByRole("rowheader").map((cell) => cell.textContent);
    expect(names).toEqual(["Invented public league", "Invented large league", "Invented league 900"]);
  });

  it("links an analysed league and shows my place in it", async () => {
    openLeagues();
    await loaded();
    expect(screen.getByRole("link", { name: "Invented league 900" })).toHaveAttribute("href", "/leagues/900");
    const analysed = row("Invented league 900");
    expect(analysed).toHaveTextContent(/4.*3.*690.*Complete\s*4 of 4 entries, GW12/);
  });

  it("lists skipped leagues with the reason, no link and no rank", async () => {
    openLeagues();
    await loaded();
    expect(row("Invented large league")).toHaveTextContent("skipped — 215 entries exceeds the cap of 100");
    expect(row("Invented public league")).toHaveTextContent(/250,000.*–.*–.*skipped — public league/);
    expect(within(table()).getAllByRole("link")).toHaveLength(1);
  });

  it.each<[string, Partial<LeagueItem>, string]>([
    ["not analysed yet", { last_run: null }, "Not analysed for GW12 yet"],
    // The newest run can be of an earlier gameweek than the list, so the row names it.
    ["failed for an earlier gameweek", { ingested_gameweek: 10, last_run: failedRun(11) }, "The GW11 analysis failed"],
    ["failed for no known gameweek", { last_run: failedRun(null) }, "The last analysis failed"],
  ])("has no link for an eligible league that is %s", async (_, change, words) => {
    openLeagues({ body: withLeague({ analysed: false, metrics_status: null, n_entries: null, expected_entries: null, ...change }) });
    await loaded();
    expect(row("Invented league 900")).toHaveTextContent(words);
    expect(within(table()).queryByRole("link")).not.toBeInTheDocument();
  });

  it("keeps the figures of an analysed league whose newest run failed, and says that it did", async () => {
    openLeagues({ body: withLeague({ last_run: failedRun(11) }) });
    await loaded();
    expect(row("Invented league 900")).toHaveTextContent(/Complete\s*4 of 4 entries, GW12\s*The GW11 analysis failed\s*HTTP 503$/);
    expect(screen.getByText("The GW11 analysis failed")).toHaveClass("text-notice");
    expect(screen.getByRole("link", { name: "Invented league 900" })).toBeVisible();
  });

  it.each([
    ["without an analysis", { analysed: false, metrics_status: null, n_entries: null, expected_entries: null }],
    ["beside the last good analysis", {}],
  ])("shows why the newest run failed exactly as the API says it, %s", async (_, change) => {
    const error = "HTTP 503 from <b>FPL</b> for leagues-classic/900/standings/: try later";
    openLeagues({ body: withLeague({ ...change, last_run: { ...failedRun(11), error } }) });
    await loaded();
    expect(screen.getByText(error)).toHaveClass("text-muted-foreground");
    expect(row("Invented league 900").querySelector("b")).toBeNull();
  });

  it("adds nothing under a failure without a reason", async () => {
    openLeagues({ body: withLeague({ last_run: { ...failedRun(11), error: null } }) });
    await loaded();
    expect(row("Invented league 900")).toHaveTextContent(/The GW11 analysis failed$/);
  });

  it("says nothing of a failure when the newest run succeeded", async () => {
    openLeagues();
    await loaded();
    expect(screen.queryByText(/analysis failed/)).not.toBeInTheDocument();
  });

  it("marks a partial league and names it in the banner", async () => {
    openLeagues({ body: withLeague({ metrics_status: "partial", expected_entries: 5 }, { status: "partial", partial: missingEntry }) });
    await loaded();
    expect(row("Invented league 900")).toHaveTextContent(/Partial\s*4 of 5 entries, GW12/);
    expect(screen.getByRole("listitem")).toHaveTextContent("Invented league 900 is incomplete. Computed over 4 of 5 entries.");
  });

  it("opens the gameweek it shows when that may not be the current one", async () => {
    openLeagues({ body: { ...leaguesExample, status: "stale", stale: { ...upstreamDown, reason: "awaiting_ingest" } } });
    await loaded();
    expect(screen.getByRole("listitem")).toHaveTextContent("The new gameweek has not been loaded yet. This is still GW12");
    expect(screen.getByRole("link", { name: "Invented league 900" })).toHaveAttribute("href", "/leagues/900?gw=12");
  });

  it("says when there is no league", async () => {
    openLeagues({ body: { ...leaguesExample, leagues: [] } });
    expect(await screen.findByText("You are not in any league.")).toBeVisible();
  });

  it("shows its title and headings while it loads", () => {
    openLeagues();
    expect(screen.getByRole("heading", { level: 1, name: "Your leagues" })).toBeVisible();
    expect(table()).toHaveAttribute("aria-busy", "true");
    expect(within(table()).getByRole("columnheader", { name: "Analysis" })).toBeInTheDocument();
  });

  it.each([
    ["the endpoint is missing", { status: 404, body: apiError("not_found", { path: "/api/v1/leagues" }) }],
    ["the API cannot be reached", "unreachable" as const],
  ])("offers another try when %s", async (_, reply) => {
    openLeagues(reply);
    expect(await screen.findByRole("heading", { level: 1, name: "DeltaXI could not load this page" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });

  it("explains that my entry has not been loaded, in the words of this page", async () => {
    openLeagues({ status: 404, body: apiError("no_squad_yet", { reason: "entry_not_ingested", last_error: null, next_deadline_time: null }) });
    expect(await screen.findByRole("heading", { level: 1, name: "No squad to show yet" })).toBeVisible();
    expect(screen.getByText("Your entry has not been loaded from FPL. Your leagues appear here after the next refresh.")).toBeVisible();
  });
});
