import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { LeagueAssetOut } from "@/lib/api";
import { apiError } from "@/test/render";
import { openLeague, overviewExample, partialOverview, showLeague, upstreamDown } from "@/test/leagues";

const table = () => screen.getByRole("table", { name: /threat table/i });
const rows = () => within(table()).getAllByRole("row").slice(1);
const names = () => rows().map((r) => /^P\d\d/.exec(r.textContent ?? "")?.[0]);
const showThreat = (rank_threat: LeagueAssetOut[] = overviewExample.rank_threat) =>
  showLeague({ view: "threat", overview: { body: { ...overviewExample, rank_threat } } });
const marks = (row: HTMLElement) =>
  ["me", "league"].map((who) => row.querySelector<HTMLElement>(`[data-mark="${who}"]`)!.style.left);

describe("the threat table", () => {
  it("counts the threats and lists them in the API's order", async () => {
    await showThreat();
    expect(screen.getByText("8 players help the league more than they help you, worst first.")).toBeVisible();
    expect(names()).toEqual(["P16", "P12", "P17", "P18", "P10", "P19", "P20", "P21"]);
  });

  it("never sorts them itself", async () => {
    await showThreat([...overviewExample.rank_threat].reverse());
    expect(names()).toEqual(["P21", "P20", "P19", "P10", "P18", "P17", "P12", "P16"]);
  });

  it("counts one", async () => {
    await showThreat(overviewExample.rank_threat.slice(0, 1));
    expect(screen.getByText("1 player helps the league more than they help you.")).toBeVisible();
  });

  it("links to the player, who then leads back to this view", async () => {
    await showThreat();
    const link = within(rows()[4]!).getByRole("link", { name: "P10" });
    expect(link).toHaveAttribute("href", "/players/9010?league=900&view=threat");
  });

  it("shows each field of a threat", async () => {
    await showThreat();
    const cells = within(rows()[4]!).getAllByRole("cell").map((cell) => cell.textContent);
    expect(within(rows()[4]!).getByRole("rowheader")).toHaveTextContent("P10 INV MID");
    const headers = within(table()).getAllByRole("columnheader").map((cell) => cell.textContent?.trim());
    expect(headers).toEqual([
      "Player", "In the squad of", "ML-Own", "ML-EO", "You", "0% 50% 100% 150% 200%", "Net exposure",
    ]);
    // Each cell starts with its column's name, which only a phone shows; the drawing has no text.
    expect(cells).toEqual([
      "In the squad of4 of 4 entries", "ML-Own100.00%", "ML-EO125.00%", "You×1", "", "Net exposure−25.00",
    ]);
    expect(rows()[0]).toHaveTextContent("Not owned");
    expect(rows()[1]).toHaveTextContent("Bench");
  });

  it("draws me at 100 times my multiplier and the league at its ML-EO", async () => {
    await showThreat();
    expect(marks(rows()[4]!)).toEqual(["50%", "62.5%"]);
    expect(marks(rows()[0]!)).toEqual(["0%", "37.5%"]);
    expect(within(table()).getByRole("columnheader", { name: /0%.*200%/ })).toBeInTheDocument();
  });

  it("widens the scale to the next 50 when ML-EO passes 200%", async () => {
    const [first, ...rest] = overviewExample.rank_threat;
    await showThreat([{ ...first!, ml_eo_pct: "200.01", net_exposure_pp: "-200.01" }, ...rest]);
    expect(within(table()).getByRole("columnheader", { name: /200%.*250%/ })).toBeInTheDocument();
    expect(marks(rows()[4]!)).toEqual(["40%", "50%"]);
  });

  it("says when nobody is a threat, under the same headings", async () => {
    await showThreat([]);
    expect(rows()).toHaveLength(1);
    expect(rows()[0]).toHaveTextContent("No player in this league gains your rivals more than you.");
    expect(within(table()).getByRole("columnheader", { name: "ML-EO" })).toBeInTheDocument();
    expect(screen.queryByText(/worst first/)).not.toBeInTheDocument();
  });
});

describe("the threat view", () => {
  it("is the marked one, and does not ask for the comparison", async () => {
    const { fetchMock } = await showThreat();
    expect(screen.getByRole("link", { name: "Threat table" })).toHaveAttribute("aria-current", "page");
    expect(fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.includes("differentials"))).toEqual([]);
  });

  it("carries the stale and partial banners", async () => {
    await showLeague({
      view: "threat",
      overview: { body: { ...partialOverview, status: "stale", stale: { ...upstreamDown, reason: "refresh_failed", last_error: "HTTP 503" } } },
    });
    const [first, second] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent("The last refresh failed.");
    expect(first).toHaveTextContent("HTTP 503");
    expect(second).toHaveTextContent("Invented league 900 is incomplete. Computed over 4 of 5 entries. 1 entry is missing: 105.");
  });

  it("shows empty rows while it loads", () => {
    openLeague({ view: "threat" });
    expect(table()).toHaveAttribute("aria-busy", "true");
    expect(rows()).toHaveLength(8);
  });

  it("explains an error in place of the table", async () => {
    openLeague({ view: "threat", overview: { status: 404, body: apiError("no_league_data", { league_id: 900, gameweek: 13 }) } });
    expect(await screen.findByRole("heading", { level: 1, name: "No data for this league in gameweek 13" })).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
