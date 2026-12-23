import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { FixtureFact, PlayerResponse, PlayerStatus, Position } from "@/lib/api";
import { afterFreeHit } from "@/test/free-hit";
import { missingEntry, upstreamDown } from "@/test/leagues";
import {
  inventedPlayer,
  leagueOfP08,
  openPlayer,
  playerExample,
  showPlayer,
  withFacts,
  withLeague,
  withProfile,
} from "@/test/player";
import { apiError } from "@/test/render";

const section = (name: string) => screen.getByRole("region", { name });
const fixtures = () => section("Next five fixtures");
const gameweeks = () => within(fixtures()).getAllByRole("listitem");
const valueIn = (region: HTMLElement, label: string) => {
  const term = within(region).getByText(label, { selector: "dt" });
  return term.parentElement!.querySelector("dd")!;
};
const value = (label: string) => valueIn(section("Form and price"), label);
const [first, second, ...later] = playerExample.squad_facts!.fixtures as [FixtureFact, FixtureFact, ...FixtureFact[]];

describe("the head", () => {
  it("names the player, the team, their place in my squad and the date of the data", async () => {
    await showPlayer();
    expect(screen.getByText("Man City, forward. In your starting XI as captain at the GW12 deadline.")).toBeVisible();
    expect(screen.getByText("Player data from 29 Nov, 19:50 UTC")).toBeVisible();
  });

  it.each<[string, PlayerResponse, string]>([
    ["a starter", withFacts({ is_captain: false }), "In your starting XI"],
    ["the vice-captain", withFacts({ is_captain: false, is_vice_captain: true }), "In your starting XI as vice-captain"],
    ["slot 11", withFacts({ squad_slot: 11, is_captain: false }), "In your starting XI"],
    ["slot 12", withFacts({ squad_slot: 12, is_captain: false }), "On your bench"],
    ["somebody else's player", { ...playerExample, in_my_squad: false, squad_facts: null }, "Not in your squad"],
    ["my player without facts", { ...playerExample, squad_facts: null }, "In your squad"],
  ])("says where %s stands", async (_, body, place) => {
    await showPlayer(body);
    expect(screen.getByText(`Man City, forward. ${place} at the GW12 deadline.`)).toBeVisible();
  });

  it("names the gameweek of the squad given back after a Free Hit", async () => {
    await showPlayer(afterFreeHit(playerExample));
    expect(screen.getByText("Man City, forward. In your starting XI as captain at the GW11 deadline.")).toBeVisible();
  });

  it.each<[Position, string]>([
    ["GKP", "goalkeeper"],
    ["DEF", "defender"],
    ["MID", "midfielder"],
    ["FWD", "forward"],
  ])("writes out %s", async (position, words) => {
    await showPlayer(withProfile({ position }));
    expect(screen.getByText(new RegExp(`^Man City, ${words}\\.`))).toBeVisible();
  });

  it("leads back to the report, or to the screen it was opened from", async () => {
    const { unmount } = await showPlayer();
    expect(screen.getByRole("link", { name: "Report" })).toHaveAttribute("href", "/");
    unmount();
    await showPlayer(playerExample, { league: "900", view: "threat", gw: "12" });
    expect(screen.getByRole("link", { name: "Threat table" })).toHaveAttribute("href", "/leagues/900?view=threat&gw=12");
  });
});

describe("the fixtures", () => {
  it("shows each gameweek's opponent, venue, kick-off and difficulty", async () => {
    await showPlayer();
    expect(gameweeks().map((item) => item.textContent)).toEqual([
      expect.stringContaining("GW13: LEE at home, Wed 2 Dec, 19:30, difficulty 3."),
      expect.stringContaining("GW14: BRE away, Sat 5 Dec, 20:00, difficulty 4."),
      expect.stringContaining("GW15: CHE at home, Sat 12 Dec, 17:30, difficulty 4."),
      expect.stringContaining("GW16: HUL at home, Sat 19 Dec, 15:00, difficulty 2."),
      expect.stringContaining("GW17: NEW away, Sat 26 Dec, 20:00, difficulty 3."),
    ]);
    expect(within(gameweeks()[0]!).getByText("LEE H")).toBeVisible();
    expect(within(gameweeks()[0]!).getByText("Wed 2 Dec, 19:30")).toBeVisible();
    expect(fixtures()).toHaveTextContent("FPL’s difficulty rating (FDR), 1 to 5. Kick-off times in UTC.");
  });

  it("draws a harder fixture taller and darker", async () => {
    await showPlayer();
    const blocks = [...fixtures().querySelectorAll<HTMLElement>("[data-fdr]")];
    expect(blocks.map((block) => block.textContent)).toEqual(["3", "4", "4", "2", "3"]);
    expect(blocks.map((block) => block.style.getPropertyValue("--fdr"))).toEqual(["3", "4", "4", "2", "3"]);
    expect(blocks[1]).toHaveClass("bg-fdr-4");
    expect(blocks[3]).toHaveClass("bg-fdr-2");
  });

  it("says when a kick-off has no time", async () => {
    await showPlayer(withFacts({ fixtures: [{ ...first, kickoff_time: null }, second, ...later] }));
    expect(within(gameweeks()[0]!).getByText("Time not set")).toBeVisible();
  });

  it("names no zone when there is no time at all", async () => {
    const without = [first, second, ...later].map((fixture) => ({ ...fixture, kickoff_time: null }));
    await showPlayer(withFacts({ fixtures: without }));
    expect(fixtures()).not.toHaveTextContent("Kick-off times");
  });

  it("keeps a blank gameweek's column", async () => {
    await showPlayer(
      withFacts({ fixtures: [first, ...later], fixture_counts: { ...playerExample.squad_facts!.fixture_counts, 14: 0 } }),
    );
    expect(gameweeks()).toHaveLength(5);
    expect(gameweeks()[1]).toHaveTextContent(/GW14.*Blank/);
  });

  it("puts both fixtures of a double gameweek in its column", async () => {
    await showPlayer(
      withFacts({
        fixtures: [first, { ...second, gameweek: 13 }, ...later],
        fixture_counts: { ...playerExample.squad_facts!.fixture_counts, 13: 2, 14: 0 },
      }),
    );
    expect(gameweeks()).toHaveLength(5);
    expect(gameweeks()[0]).toHaveTextContent(/GW13: LEE at home.*GW13: BRE away/);
  });

  it("shows the averages as FPL's ratings give them, and a dash for one that does not exist", async () => {
    await showPlayer(withFacts({ next5_avg_fdr: "3.25", prev5_avg_fdr: null }));
    expect(valueIn(fixtures(), "Next 3 average")).toHaveTextContent(/^3\.67$/);
    expect(valueIn(fixtures(), "Next 5 average")).toHaveTextContent(/^3\.25$/);
    expect(valueIn(fixtures(), "Previous 5 average")).toHaveTextContent(/^–$/);
  });

  it("is only worked out for my own players", async () => {
    await showPlayer({ ...playerExample, in_my_squad: false, squad_facts: null });
    expect(fixtures()).toHaveTextContent("Fixtures are only worked out for players in your squad.");
    expect(within(fixtures()).queryByRole("listitem")).not.toBeInTheDocument();
    expect(within(fixtures()).queryByText("Next 3 average")).not.toBeInTheDocument();
  });

  it("does not call my own player somebody else's when the facts are not there", async () => {
    await showPlayer({ ...playerExample, squad_facts: null });
    expect(fixtures()).toHaveTextContent("The fixture run for this squad has not been worked out yet.");
    expect(fixtures()).not.toHaveTextContent("only worked out for players in your squad");
    expect(within(fixtures()).queryByRole("listitem")).not.toBeInTheDocument();
  });
});

describe("form and price", () => {
  it("shows FPL's figures as they are", async () => {
    await showPlayer();
    const shown = within(section("Form and price")).getAllByRole("term").map((term) => [
      term.textContent,
      term.parentElement!.querySelector("dd")!.textContent,
    ]);
    expect(shown).toEqual([
      ["Availability", "Available"],
      ["Chance of playing next round", "100%"],
      ["Form", "3.8"],
      ["Expected points next round, by FPL", "3.8"],
      ["Owned by", "75.4%"],
      ["Price now", "£15.7m"],
      ["Price change this gameweek", "0.0"],
      ["Transfers in this gameweek", "18,554"],
      ["Transfers out this gameweek", "17,764"],
      ["Net transfers", "+790"],
    ]);
  });

  it("does not turn missing news into a chance, or a missing expectation into a number", async () => {
    await showPlayer(withProfile({ chance_of_playing_next_round: null, ep_next: null }));
    expect(value("Chance of playing next round")).toHaveTextContent(/^No news from FPL$/);
    expect(value("Expected points next round, by FPL")).toHaveTextContent(/^–$/);
  });

  it.each<[PlayerStatus, number, string]>([
    ["d", 75, "Doubtful 75%"],
    ["i", 0, "Injured 0%"],
    ["s", 0, "Suspended 0%"],
    ["u", 0, "Unavailable 0%"],
    ["n", 0, "Not in squad 0%"],
  ])("shows status %s with FPL's news under it", async (status, chance, words) => {
    // Vuskovic's news in the report example.
    const news = "Ankle injury - 75% chance of playing";
    await showPlayer(withProfile({ status, chance_of_playing_next_round: chance, news }));
    expect(value("Availability")).toHaveTextContent(`${words} ${news}`);
  });

  it("gives the direction of a price change and of the transfers in words and signs", async () => {
    const { unmount } = await showPlayer(withProfile({ cost_change_event: -1, net_transfers_event: -790 }));
    expect(value("Price change this gameweek")).toHaveTextContent("down 0.1");
    expect(value("Net transfers")).toHaveTextContent("−790");
    unmount();
    await showPlayer(withProfile({ cost_change_event: 1 }));
    expect(value("Price change this gameweek")).toHaveTextContent("up 0.1");
  });
});

describe("in my leagues", () => {
  const leagues = () => section("In your leagues");
  const league = () => within(leagues()).getByRole("region", { name: "Invented league 900" });
  const owners = () => within(league()).getByRole("table", { name: "Owned by" });
  const owner = (name: string) => within(owners()).getByRole("rowheader", { name: new RegExp(`^Invented entry ${name}`) }).closest("tr")!;

  it("says when no league has been analysed", async () => {
    await showPlayer();
    expect(leagues()).toHaveTextContent(
      "None of your leagues has been analysed yet, so there is no league ownership to show.",
    );
    expect(within(leagues()).getByRole("link", { name: "See your leagues" })).toHaveAttribute("href", "/leagues");
  });

  it("shows the coverage and the league's figures", async () => {
    await showPlayer(inventedPlayer);
    expect(within(league()).getByRole("link", { name: "Invented league 900" })).toHaveAttribute("href", "/leagues/900");
    expect(league()).toHaveTextContent("GW12, computed over 4 of 4 entries, 29 Nov, 19:51 UTC");
    expect(valueIn(league(), "Owned by")).toHaveTextContent("4 of 4");
    expect(valueIn(league(), "ML-Own")).toHaveTextContent("100.00%");
    expect(valueIn(league(), "ML-EO")).toHaveTextContent("175.00%");
    expect(valueIn(league(), "Your multiplier")).toHaveTextContent("×2");
    expect(valueIn(league(), "Net exposure, pp")).toHaveTextContent("+25.00");
  });

  it.each([
    ["25.00", "+25.00", "text-mine", "text-against"],
    ["-75.00", "−75.00", "text-against", "text-mine"],
  ])("colours a net exposure of %s by its sign", async (net_exposure_pp, words, colour, other) => {
    await showPlayer(withLeague({ asset: { ...leagueOfP08.asset!, net_exposure_pp } }));
    expect(valueIn(league(), "Net exposure, pp")).toHaveTextContent(words);
    expect(valueIn(league(), "Net exposure, pp")).toHaveClass(colour);
    expect(valueIn(league(), "Net exposure, pp")).not.toHaveClass(other);
  });

  it("gives no side to a net exposure of zero", async () => {
    await showPlayer(withLeague({ asset: { ...leagueOfP08.asset!, net_exposure_pp: "0.00" } }));
    expect(valueIn(league(), "Net exposure, pp")).toHaveTextContent(/^0\.00$/);
    expect(valueIn(league(), "Net exposure, pp")).not.toHaveClass("text-mine");
    expect(valueIn(league(), "Net exposure, pp")).not.toHaveClass("text-against");
  });

  it("lists the owners in the API's order with rank, points, slot, multiplier and armband", async () => {
    await showPlayer(inventedPlayer);
    const headers = within(owners()).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual(["Owned by", "Rank", "Points", "Slot", "Multiplier", "Armband"]);
    const rows = within(owners()).getAllByRole("row").slice(1);
    // Each cell starts with its column's name, which only a phone shows.
    expect(rows.map((row) => row.textContent)).toEqual([
      "Invented entry C Invented manager CRank2Points698Slot8Multiplier×3TC",
      "Invented entry A (you) Invented manager ARank3Points690Slot8Multiplier×2C",
      "Invented entry B Invented manager BRank1Points702Slot8Multiplier×1",
      "Invented entry D Invented manager DRank4Points650Slot8Multiplier×1",
    ]);
    expect(within(owner("C")).getByRole("img", { name: "Triple Captain" })).toBeVisible();
    expect(within(owner("A")).getByRole("img", { name: "Captain" })).toBeVisible();
    expect(within(owner("B")).queryByRole("img")).not.toBeInTheDocument();
  });

  it("marks a vice-captain", async () => {
    const vice = { ...leagueOfP08.owners[2]!, is_vice_captain: true };
    await showPlayer(withLeague({ owners: [vice] }));
    expect(within(owner("B")).getByRole("img", { name: "Vice-captain" })).toBeVisible();
  });

  it("links every owner but me to our comparison", async () => {
    await showPlayer(inventedPlayer);
    const links = within(owners()).getAllByRole("link").map((link) => [link.textContent, link.getAttribute("href")]);
    expect(links).toEqual([
      ["Invented entry C", "/leagues/900/entries/103"],
      ["Invented entry B", "/leagues/900/entries/102"],
      ["Invented entry D", "/leagues/900/entries/104"],
    ]);
  });

  it("names the league's gameweek in its links while the data is stale", async () => {
    await showPlayer({ ...inventedPlayer, status: "stale", stale: { ...upstreamDown, reason: "awaiting_ingest" } });
    expect(within(leagues()).getByRole("link", { name: "Invented league 900" })).toHaveAttribute("href", "/leagues/900?gw=12");
    expect(within(owners()).getByRole("link", { name: "Invented entry B" })).toHaveAttribute(
      "href",
      "/leagues/900/entries/102?gw=12",
    );
  });

  it("says when nobody in a league owns the player", async () => {
    await showPlayer(withLeague({ asset: null, owners: [] }));
    expect(league()).toHaveTextContent("Nobody in Invented league 900 owns this player.");
    expect(within(league()).queryByRole("table")).not.toBeInTheDocument();
    expect(within(league()).queryByText("ML-Own")).not.toBeInTheDocument();
  });

  it("claims no more than the entries it has when the league is partial", async () => {
    const partial = { metrics_status: "partial", expected_entries: 5, missing_entry_ids: [105] } as const;
    const body = withLeague({ ...partial, missing_entry_ids: [105], asset: null, owners: [] });
    await showPlayer({ ...body, status: "partial", partial: missingEntry });
    expect(screen.getByText("Invented league 900 is incomplete.")).toBeVisible();
    expect(league()).toHaveTextContent("GW12, computed over 4 of 5 entries");
    expect(league()).toHaveTextContent("Nobody in Invented league 900 owns this player, among the entries we have.");
  });
});

describe("the condition of the data", () => {
  it("shows no banner for complete data", async () => {
    await showPlayer();
    expect(screen.queryByText(/not been loaded yet|cannot be reached|incomplete/)).not.toBeInTheDocument();
  });

  it("names the squad's gameweek, not the snapshot's, while the new one is awaited", async () => {
    await showPlayer({
      ...playerExample,
      status: "stale",
      stale: { ...upstreamDown, reason: "awaiting_ingest" },
    });
    const banner = screen.getByText("The new gameweek has not been loaded yet.").closest("li")!;
    expect(banner).toHaveTextContent("This is still GW12, from 29 Nov, 19:51 UTC.");
  });

  it("shows five blocks and ten bars while it loads", () => {
    openPlayer();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the player");
    expect(fixtures().querySelectorAll("[data-placeholder]")).toHaveLength(5);
    expect(within(section("Form and price")).getAllByRole("term")).toHaveLength(10);
    expect(section("Form and price")).not.toHaveTextContent(/\d/);
    expect(screen.getByRole("link", { name: "Report" })).toBeVisible();
  });

  it.each([
    [404, "player_not_found", { element_id: 411 }, "FPL has no player with this ID"],
    [404, "no_squad_yet", { reason: "entry_not_ingested" }, "No squad to show yet"],
    [422, "validation_error", { errors: [] }, "This address is not valid"],
  ])("answers %i %s in words and shows no figures", async (status, code, details, title) => {
    openPlayer({ status, body: apiError(code, details) });
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  it("says that a player's figures are not stored yet, and that none are borrowed", async () => {
    const missing = "snapshot of player 411 for gameweek 13";
    openPlayer({ status: 503, body: apiError("data_incomplete", { missing }) });
    expect(await screen.findByRole("heading", { level: 1, name: "This player’s data is not stored yet" })).toBeVisible();
    expect(screen.getByText(/nothing from another gameweek is shown/i)).toHaveTextContent(`Missing: ${missing}.`);
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  it.each([
    ["db_unavailable", { status: 503, body: apiError("db_unavailable") }],
    ["internal_error", { status: 500, body: apiError("internal_error") }],
    ["no answer", "unreachable" as const],
  ])("offers another try after %s", async (_, reply) => {
    openPlayer(reply);
    expect(await screen.findByRole("heading", { level: 1, name: "DeltaXI could not load this page" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });
});
