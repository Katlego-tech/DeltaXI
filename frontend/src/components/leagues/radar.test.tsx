import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { LeagueAssetOut, LeagueOverviewResponse } from "@/lib/api";
import meExample from "@/lib/__fixtures__/me.json";
import { LEAGUE_NOTE, playedFreeHit } from "@/test/free-hit";
import { apiError } from "@/test/render";
import {
  differentialsExample,
  openLeague,
  overviewExample,
  partialOverview,
  showLeague,
  upstreamDown,
} from "@/test/leagues";

const radar = () => screen.getByRole("table", { name: /differential radar/i });
const group = (name: string) => within(radar()).getByRole("rowheader", { name: new RegExp(`^${name}`) }).closest("tbody")!;
const playersIn = (name: string) =>
  within(group(name))
    .getAllByRole("rowheader")
    .slice(1)
    .map((cell) => /^P\d\d/.exec(cell.textContent ?? "")?.[0]);
const row = (name: string) => within(radar()).getByRole("rowheader", { name: new RegExp(`^${name}`) }).closest("tr")!;
const bar = (name: string) => row(name).querySelector<HTMLElement>("[data-bar]");
const comparison = () => screen.getByRole("region", { name: /leader|lead this league/i });

const withAssets = (assets: LeagueAssetOut[]): LeagueOverviewResponse => ({ ...overviewExample, assets });
const changed = (web_name: string, change: Partial<LeagueAssetOut>) =>
  withAssets(overviewExample.assets.map((asset) => (asset.web_name === web_name ? { ...asset, ...change } : asset)));

describe("the head", () => {
  it("names the league, its coverage and when it was computed", async () => {
    await showLeague();
    expect(screen.getByText("GW12, computed over 4 of 4 entries.")).toBeVisible();
    expect(screen.getByText("Computed 29 Nov, 19:51 UTC")).toBeVisible();
    expect(screen.getByRole("link", { name: "Leagues" })).toHaveAttribute("href", "/leagues");
  });

  it.each(["radar", "threat"] as const)("says on the %s that my squad here is the one of my Free Hit", async (view) => {
    await showLeague({ view, me: { body: playedFreeHit } });
    expect(await screen.findByText(LEAGUE_NOTE)).toBeVisible();
  });

  it.each([
    ["without a Free Hit", overviewExample, meExample],
    ["for a gameweek before the Free Hit", { ...overviewExample, gameweek: 11 }, playedFreeHit],
  ])("does not speak of a Free Hit squad %s", async (_, overview, me) => {
    const { fetchMock } = await showLeague({ overview: { body: overview }, me: { body: me } });
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    await act(async () => {});
    expect(screen.queryByText(/Free Hit squad/)).not.toBeInTheDocument();
  });

  it("links the two views and marks the one shown", async () => {
    await showLeague();
    const views = screen.getByRole("navigation", { name: "League views" });
    expect(within(views).getByRole("link", { name: "Differential radar" })).toHaveAttribute("aria-current", "page");
    const threat = within(views).getByRole("link", { name: "Threat table" });
    expect(threat).toHaveAttribute("href", "/leagues/900?view=threat");
    expect(threat).not.toHaveAttribute("aria-current");
  });

  it("carries the gameweek of the address to the API and to both views", async () => {
    const { fetchMock } = await showLeague({ gw: "12" });
    const asked = fetchMock.mock.calls.map(([url]) => String(url).split("/api/v1")[1]);
    expect(asked.sort()).toEqual(["/leagues/900/differentials?gw=12", "/leagues/900/overview?gw=12", "/me"]);
    expect(screen.getByRole("link", { name: "Differential radar" })).toHaveAttribute("href", "/leagues/900?gw=12");
    expect(screen.getByRole("link", { name: "Threat table" })).toHaveAttribute("href", "/leagues/900?view=threat&gw=12");
  });
});

describe("the split", () => {
  it("separates what only rivals own, what only I own and what we share, in the API's order", async () => {
    await showLeague();
    expect(playersIn("Only rivals own")).toEqual(["P16", "P17", "P18", "P19", "P20", "P21"]);
    expect(playersIn("Only you own")).toEqual(["P09", "P15"]);
    expect(playersIn("You and rivals own")).toEqual([
      "P08", "P10", "P01", "P02", "P03", "P05", "P06", "P11", "P07", "P12", "P04", "P13", "P14",
    ]);
  });

  it("keeps the API's order when it is not the order of any column", async () => {
    await showLeague({ overview: { body: withAssets([...overviewExample.assets].reverse()) } });
    expect(playersIn("Only rivals own")).toEqual(["P21", "P20", "P19", "P18", "P17", "P16"]);
  });

  it("says so when a group is empty", async () => {
    await showLeague({ overview: { body: withAssets(overviewExample.assets.filter((a) => a.in_my_squad && a.owners_count > 1)) } });
    expect(group("Only rivals own")).toHaveTextContent("None. Rivals own nobody you lack.");
    expect(group("Only you own")).toHaveTextContent("None. No player is only yours.");
  });
});

describe("a player", () => {
  it("shows ownership, effective ownership and net exposure as the API gives them", async () => {
    await showLeague();
    const headers = within(radar()).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual(["Player", "ML-Own", "ML-EO", "You", "League gains Net exposure, pp You gain"]);
    // Each cell starts with its column's name, which only a phone shows.
    const cells = (name: string) => within(row(name)).getAllByRole("cell").map((cell) => cell.textContent);
    expect(cells("P08")).toEqual(["ML-Own100.00%", "ML-EO175.00%", "You×2", "Net exposure, pp +25.00"]);
    expect(cells("P16")).toEqual(["ML-Own50.00%", "ML-EO75.00%", "YouNot owned", "Net exposure, pp −75.00"]);
    expect(cells("P01")).toEqual(["ML-Own100.00%", "ML-EO100.00%", "You×1", "Net exposure, pp 0.00"]);
    expect(within(row("P16")).getByRole("rowheader")).toHaveTextContent("INV MID");
  });

  it("links to the player, who then leads back here", async () => {
    await showLeague({ gw: "12" });
    const link = within(row("P16")).getByRole("link", { name: "P16" });
    expect(link).toHaveAttribute("href", "/players/9016?league=900&gw=12");
  });

  it.each([
    ["P08", {}, "×2"],
    ["P15", {}, "Bench"],
    ["P16", {}, "Not owned"],
    // Bench Boost: a place on the bench, and a multiplier.
    ["P15", { my_multiplier: 1 }, "×1"],
    // A starter FPL gave no multiplier is not on the bench.
    ["P09", { my_multiplier: 0 }, "×0"],
  ])("says what %s with %o is to me: %s", async (name, change, words) => {
    await showLeague({ overview: { body: changed(name, change) } });
    expect(within(row(name)).getByText(words)).toBeInTheDocument();
  });

  it("draws the exposure from the zero line: against me left, for me right, zero nowhere", async () => {
    await showLeague();
    const [against, againstFigure] = bar("P16")!.children;
    expect(against).toHaveClass("right-1/2", "bg-against");
    expect(against).not.toHaveClass("bg-mine");
    expect(againstFigure).toHaveClass("right-[calc(50%+var(--reach))]", "text-against");
    const [mine, mineFigure] = bar("P09")!.children;
    expect(mine).toHaveClass("left-[calc(50%+1px)]", "bg-mine");
    expect(mine).not.toHaveClass("bg-against");
    expect(mineFigure).toHaveClass("left-[calc(50%+var(--reach))]", "text-mine");
    expect(bar("P01")).toBeNull();
  });

  it("scales the bars to at least 100 points, or to the largest on the page", async () => {
    const { unmount } = await showLeague();
    expect(bar("P16")!.style.getPropertyValue("--share")).toBe("0.75");
    unmount();
    await showLeague({ overview: { body: changed("P09", { net_exposure_pp: "300.00" }) } });
    expect(bar("P09")!.style.getPropertyValue("--share")).toBe("1");
    expect(bar("P16")!.style.getPropertyValue("--share")).toBe("0.25");
  });
});

describe("the condition of the data", () => {
  it("shows no banner for complete data", async () => {
    await showLeague();
    expect(screen.queryByText(/is incomplete/)).not.toBeInTheDocument();
  });

  it("names the league, the entries that are missing and what the groups are then worth", async () => {
    await showLeague({ overview: { body: partialOverview } });
    expect(
      screen.getByText((_, element) => element?.tagName === "LI" && /Invented league 900 is incomplete/.test(element.textContent!)),
    ).toHaveTextContent("Computed over 4 of 5 entries. 1 entry is missing: 105.");
    expect(screen.getByText("GW12, computed over 4 of 5 entries.")).toBeVisible();
    expect(group("Only you own")).toHaveTextContent("among the entries we have");
  });

  it("shows stale and partial together, stale first", async () => {
    await showLeague({ overview: { body: { ...partialOverview, status: "stale", stale: upstreamDown } } });
    const [first, second] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent("FPL cannot be reached.");
    expect(second).toHaveTextContent("Invented league 900 is incomplete.");
  });
});

describe("you against the leader", () => {
  it("shows both entries and where we differ, in the API's order", async () => {
    await showLeague();
    const table = await within(comparison()).findByRole("table", { name: /where you differ/i });
    expect(comparison()).toHaveTextContent(/Invented entry B\s*rank 1\s*702/);
    expect(comparison()).toHaveTextContent(/Invented entry A \(you\)\s*rank 3\s*690/);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual(["P16×0×2−2", "P04×1×0+1", "P08×2×1+1", "P09×1×0+1", "P12×0×1−1"]);
  });

  it.each([
    [null, "/leagues/900/entries/102", "/players/9016?league=900"],
    ["12", "/leagues/900/entries/102?gw=12", "/players/9016?league=900&gw=12"],
  ])("links to both squads and to each player, gameweek %s", async (gw, squads, player) => {
    await showLeague({ gw });
    expect(await screen.findByRole("link", { name: "Compare both squads" })).toHaveAttribute("href", squads);
    expect(within(comparison()).getByRole("link", { name: "P16" })).toHaveAttribute("href", player);
  });

  it("compares with second place when I lead", async () => {
    await showLeague({ differentials: { body: { ...differentialsExample, compared_against: "second" } } });
    expect(await screen.findByRole("heading", { level: 2, name: "You lead this league" })).toBeVisible();
    expect(comparison()).toHaveTextContent("Compared against second place");
  });

  it("says when there is no difference", async () => {
    await showLeague({ differentials: { body: { ...differentialsExample, rows: [] } } });
    expect(await screen.findByText("You and Invented entry B have the same multipliers everywhere.")).toBeVisible();
    expect(screen.getByRole("link", { name: "Compare both squads" })).toBeVisible();
  });

  it.each([
    [
      "comparison_target_missing_picks",
      { league_id: 900, gameweek: 12, entry_id: 102, compared_against: "leader" },
      "Entry 102’s picks were not stored for gameweek 12, so there is nothing to compare.",
    ],
    ["no_comparison_target", { league_id: 900, gameweek: 12 }, "You are the only entry in this league."],
  ])("keeps the radar and says why there is no comparison: %s", async (code, details, sentence) => {
    await showLeague({ differentials: { status: 409, body: apiError(code, details) } });
    expect(await within(comparison()).findByText(sentence)).toBeVisible();
    expect(within(comparison()).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Compare both squads" })).not.toBeInTheDocument();
    expect(playersIn("Only you own")).toEqual(["P09", "P15"]);
  });

  it("does not claim the leader when it was second place whose picks are missing", async () => {
    const details = { league_id: 900, gameweek: 12, entry_id: 103, compared_against: "second" };
    await showLeague({ differentials: { status: 409, body: apiError("comparison_target_missing_picks", details) } });
    expect(await screen.findByRole("heading", { level: 2, name: "You lead this league" })).toBeVisible();
  });

  it("offers another try when only the comparison fails to load", async () => {
    const { fetchMock } = await showLeague({ differentials: "unreachable" });
    const again = await within(comparison()).findByRole("button", { name: "Try again" });
    expect(comparison()).toHaveTextContent("The comparison could not be loaded.");
    const before = fetchMock.mock.calls.length;
    await userEvent.click(again);
    expect(fetchMock.mock.calls.length).toBeGreaterThan(before);
    expect(radar()).toBeVisible();
  });
});

describe("before and without data", () => {
  it("shows the views and empty rows while it loads", () => {
    openLeague();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the league");
    expect(screen.getByRole("link", { name: "Threat table" })).toBeVisible();
    expect(radar()).toHaveAttribute("aria-busy", "true");
    expect(within(radar()).getAllByRole("row")).toHaveLength(9);
  });

  it.each([
    ["league_not_found", { league_id: 900 }, "You are not in a league with this ID"],
    ["league_skipped", { league_id: 900, skip_reason: "skipped — public league" }, "skipped — public league"],
    ["no_league_data", { league_id: 900, gameweek: 13 }, "No data for this league in gameweek 13"],
    ["my_picks_missing", { league_id: 900, gameweek: 12, manager_id: 101 }, "Your own picks for gameweek 12 are missing"],
    ["validation_error", { errors: [] }, "This address is not valid"],
  ])("explains %s and shows no numbers", async (code, details, title) => {
    const reply = { status: 404, body: apiError(code, details) };
    openLeague({ overview: reply, differentials: reply });
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByRole("link")).toBeVisible();
  });

  it("offers another try when the API cannot be reached", async () => {
    openLeague({ overview: "unreachable", differentials: "unreachable" });
    expect(await screen.findByRole("heading", { level: 1, name: "DeltaXI could not load this page" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });
});
