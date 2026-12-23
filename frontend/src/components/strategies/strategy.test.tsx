import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CaptainOption, CurrentCaptain, RivalFreeHits, TemplateLeagueFacts } from "@/lib/api";
import { upstreamDown } from "@/test/leagues";
import { afterFreeHit, GIVEN_BACK } from "@/test/free-hit";
import { apiError, reads } from "@/test/render";
import {
  captaincyExample,
  chipsExample,
  differentialsExample,
  leagueExample,
  leagueNames,
  needsLeagueExample,
  openStrategy,
  partial9002,
  showStrategy,
  swingsExample,
  templateExample,
  withFacts,
} from "@/test/strategies";

const section = (name: string | RegExp) => screen.getByRole("region", { name });
const table = (name: string | RegExp) => screen.getByRole("table", { name });
const rowsOf = (name: string | RegExp) => within(table(name)).getAllByRole("row").slice(1);
const headersOf = (name: string | RegExp) =>
  within(table(name)).getAllByRole("columnheader").map((cell) => cell.textContent?.trim());
const rowOf = (name: string | RegExp, player: string) =>
  within(table(name)).getByRole("link", { name: player }).closest("tr")!;
const namesIn = (name: string | RegExp) =>
  rowsOf(name).map((row) => within(row).getByRole("rowheader").querySelector("a")!.textContent);
const bar = (row: HTMLElement) => row.querySelector<HTMLElement>("[data-bar]")!;
const share = (row: HTMLElement) => Number(bar(row).style.getPropertyValue("--share"));
const valueIn = (region: HTMLElement, label: string) =>
  within(region).getByText(label, { selector: "dt" }).parentElement!.querySelector("dd")!;

// INVENTED: rivals of the invented leagues who played Free Hit in GW12.
const played = (earlier_squads: number, free_hit_squads: number): RivalFreeHits => ({
  chip: "freehit", gameweek: 12, earlier_squads, free_hit_squads,
});
const ONE_BACK = "1 rival played Free Hit in GW12: counted with the squad FPL has given back";
const NOT_STORED =
  "2 rivals played Free Hit in GW12: their earlier squad is not stored, so the Free Hit squad is counted";
const BOTH =
  "3 rivals played Free Hit in GW12: 2 counted with the squad FPL has given back, " +
  "1 with the Free Hit squad (earlier squad not stored)";
const pointersOf = (element: HTMLElement) => element.dataset.fact!.split(" ");
const toldAt = (league: string) =>
  ["chip", "gameweek", "earlier_squads", "free_hit_squads"].map((field) => `${league}/rival_free_hits/${field}`);

describe("the head", () => {
  it("names the strategy, the gameweek, the squad and the time, and leads back to the list", async () => {
    await showStrategy();
    expect(screen.getByRole("heading", { level: 1, name: "Captaincy, gameweek 13" })).toBeVisible();
    expect(
      screen.getByText(reads("Squad as of the GW12 deadline. Transfers since then are not visible to DeltaXI.")),
    ).toBeVisible();
    expect(screen.getByText("Checked 29 Nov, 19:52 UTC")).toBeVisible();
    expect(screen.getByRole("link", { name: "Strategies" })).toHaveAttribute("href", "/strategies");
  });

  it("says after a Free Hit that this is the squad FPL gave back", async () => {
    await showStrategy(afterFreeHit(captaincyExample));
    expect(screen.getByText(reads(GIVEN_BACK))).toBeVisible();
    expect(screen.queryByText(/Squad as of/)).not.toBeInTheDocument();
  });

  it("names the league of mini-league tactics", async () => {
    await showStrategy(leagueExample);
    expect(
      screen.getByRole("heading", { level: 1, name: "Mini-league tactics in Invented league 9001, gameweek 13" }),
    ).toBeVisible();
  });

  it("names the league in the verdict, which stays marked", async () => {
    await showStrategy(leagueExample);
    const verdict = screen.getByText(/^You are 40 points behind the leader of Invented league 9001 with 26 gameweeks left/);
    expect(verdict).toHaveAttribute("data-fact", "/strategies/minileague/verdict/summary");
  });

  it("names every league of a verdict once the names are there", async () => {
    // INVENTED league sentences, worded as the backend words them.
    const summary = "League 9001 (ML-Own at least 25.0): you own 4 of 4. League 9002 (ML-Own at least 25.0): you own 3 of 4.";
    const body = { ...templateExample, verdict: { ...templateExample.verdict, summary } };
    const { unmount } = await showStrategy(body);
    expect(screen.getByText(summary)).toBeVisible();
    unmount();
    await showStrategy(body, leagueNames);
    expect(
      await screen.findByText(summary.replace("League 9001", "Invented league 9001").replace("League 9002", "Invented league 9002")),
    ).toBeVisible();
  });

  it("prints the verdict as the backend wrote it, with its outcome", async () => {
    await showStrategy();
    expect(screen.getByText(captaincyExample.verdict.summary)).toBeVisible();
    expect(screen.getByText("Consider action")).toHaveClass("bg-foreground");
  });
});

describe("captaincy", () => {
  const OPTIONS = "Captain options";
  const { options, captain } = captaincyExample.facts;
  const withOption = (index: number, option: Partial<CaptainOption>) =>
    withFacts(captaincyExample, { options: options.map((row, i) => (i === index ? { ...row, ...option } : row)) });
  const withCaptain = (change: Partial<CurrentCaptain>) =>
    withFacts(captaincyExample, {
      options: options.filter(({ is_captain }) => !is_captain),
      options_count: 10,
      captain: { ...captain, rank: null, eligible: false, ...change },
    });

  it("lists the options in the API's order", async () => {
    const { unmount } = await showStrategy();
    expect(screen.getByRole("heading", { level: 2, name: "Your 11 captain options, by FPL expected points" })).toBeVisible();
    expect(namesIn(OPTIONS)).toEqual(options.map(({ web_name }) => web_name));
    unmount();
    await showStrategy(withFacts(captaincyExample, { options: [...options].reverse() }));
    expect(namesIn(OPTIONS)).toEqual(options.map(({ web_name }) => web_name).reverse());
  });

  it("shows each field of an option", async () => {
    await showStrategy();
    expect(headersOf(OPTIONS)).toEqual([
      "Rank", "Player", "Expected points, by FPL", "Form", "GW13 fixture, FDR", "Owned by", "Ownership",
    ]);
    const row = rowOf(OPTIONS, "Vuskovic");
    expect(within(row).getByRole("rowheader")).toHaveTextContent("Vuskovic BHA DEF Doubtful 75%");
    // Each cell starts with its column's name, which only a phone shows.
    expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "9",
      "Expected points, by FPL3.6",
      "Form4.8",
      "Fixture, FDRGW13: BOU away, difficulty 4. BOU A4.00",
      "Owned by12.1%",
      "OwnershipIn between",
    ]);
    expect(rowOf(OPTIONS, "Alysson")).toHaveTextContent("Differential");
    expect(rowOf(OPTIONS, "Haaland")).toHaveTextContent("Template");
    expect(rowOf(OPTIONS, "Haaland")).not.toHaveTextContent("Available");
  });

  it("marks the armbands and fills my captain's row", async () => {
    await showStrategy();
    const mine = rowOf(OPTIONS, "Haaland");
    expect(within(mine).getByRole("img", { name: "Captain" })).toBeVisible();
    expect(mine).toHaveClass("bg-secondary");
    expect(within(rowOf(OPTIONS, "Tavernier")).getByRole("img", { name: "Vice-captain" })).toBeVisible();
    expect(rowOf(OPTIONS, "Tavernier")).not.toHaveClass("bg-secondary");
  });

  it("draws the first in pine, my captain in ink and the rest neutral, from zero", async () => {
    await showStrategy();
    expect(bar(rowOf(OPTIONS, "Alysson"))).toHaveClass("bg-mine");
    expect(bar(rowOf(OPTIONS, "Haaland"))).toHaveClass("bg-foreground");
    for (const name of ["Tavernier", "Rice"]) {
      expect(bar(rowOf(OPTIONS, name))).toHaveClass("bg-neutral-mark");
      expect(bar(rowOf(OPTIONS, name))).not.toHaveClass("bg-mine");
    }
    expect(share(rowOf(OPTIONS, "Alysson"))).toBe(1);
    expect(share(rowOf(OPTIONS, "Haaland"))).toBeCloseTo(3.8 / 7);
  });

  it("draws my captain in pine when ranked first, still armed and filled", async () => {
    // INVENTED: Alysson, the first option, wears my armband instead of Haaland.
    const [first, ...rest] = options;
    const moved = [{ ...first!, is_captain: true }, ...rest.map((option) => ({ ...option, is_captain: false }))];
    await showStrategy(
      withFacts(captaincyExample, {
        options: moved,
        captain: { ...captain, element_id: first!.element_id, web_name: first!.web_name, rank: 1 },
      }),
    );
    const mine = rowOf(OPTIONS, "Alysson");
    expect(bar(mine)).toHaveClass("bg-mine");
    expect(bar(mine)).not.toHaveClass("bg-foreground");
    expect(within(mine).getByRole("img", { name: "Captain" })).toBeVisible();
    expect(mine).toHaveClass("bg-secondary");
    expect(bar(rowOf(OPTIONS, "Haaland"))).toHaveClass("bg-neutral-mark");
  });

  it("draws no bar for an expectation FPL did not publish", async () => {
    await showStrategy(withOption(10, { ep_next: null }));
    expect(bar(rowOf(OPTIONS, "Rice"))).toBeNull();
    expect(within(rowOf(OPTIONS, "Rice")).getAllByRole("cell")[1]).toHaveTextContent(/–$/);
  });

  it("draws only the gameweek's own fixtures, both in a double", async () => {
    const { players } = captaincyExample.squad_facts;
    const rice = players[13]!;
    const [first, second, ...later] = rice.fixtures;
    const double = { ...rice, fixtures: [first!, { ...second!, gameweek: 13 }, ...later], fixture_counts: { ...rice.fixture_counts, 13: 2 } };
    await showStrategy({
      ...captaincyExample,
      squad_facts: { ...captaincyExample.squad_facts, players: { ...players, 13: double } },
    });
    expect(within(rowOf(OPTIONS, "Rice")).getAllByTitle(/^GW13, /)).toHaveLength(2);
    expect(within(rowOf(OPTIONS, "Raya")).getAllByTitle(/^GW/)).toHaveLength(1);
  });

  it("leads to a player, who then leads back here", async () => {
    await showStrategy();
    expect(screen.getByRole("link", { name: "Haaland" })).toHaveAttribute("href", "/players/411?strategy=captaincy");
  });

  it("says that league ownership is still to come", async () => {
    await showStrategy();
    expect(
      screen.getByText("League ownership per option appears here once a private league has been analysed."),
    ).toBeVisible();
  });

  // INVENTED league figures.
  const withLeagues = (...statuses: ("complete" | "partial")[]) =>
    withFacts(captaincyExample, {
      options: options.map((option) => ({
        ...option,
        leagues: statuses.map((league_status, i) => ({
          league_id: 9001 + i, league_status, ml_own_pct: "50.00", ml_eo_pct: `${i}5.00`,
        })),
      })),
    });

  it("has a column for each league under its name, which says when the league is partial", async () => {
    await showStrategy(withLeagues("complete", "partial", "complete"), leagueNames);
    await screen.findByRole("columnheader", { name: /^Invented league 9001/ });
    expect(headersOf(OPTIONS).slice(7)).toEqual([
      "Invented league 9001 ML-EO", "Invented league 9002 ML-EO, partial", "Invented league 9003 ML-EO",
    ]);
    const cells = within(rowOf(OPTIONS, "Haaland")).getAllByRole("cell").slice(6);
    expect(cells.map((cell) => cell.textContent)).toEqual([
      "Invented league 9001 ML-EO05.00% 50.00% own",
      "Invented league 9002 ML-EO, partial15.00% 50.00% own",
      "Invented league 9003 ML-EO25.00% 50.00% own",
    ]);
    expect(screen.queryByText(/League ownership per option appears here/)).not.toBeInTheDocument();
  });

  it("marks a league's name as its id, and gives the name in full when it is cut", async () => {
    await showStrategy(withLeagues("complete", "partial"), leagueNames);
    const header = await screen.findByRole("columnheader", { name: /^Invented league 9002/ });
    const name = within(header).getByTitle("Invented league 9002");
    expect(name).toHaveTextContent(/^Invented league 9002$/);
    expect(name.dataset.fact!.split(" ")).toEqual(
      options.map((_, row) => `/strategies/captaincy/facts/options/${row}/leagues/1/league_id`),
    );
    const inRow = within(rowOf(OPTIONS, "Haaland")).getByTitle("Invented league 9002");
    expect(inRow.dataset.fact).toMatch(/^\/strategies\/captaincy\/facts\/options\/\d+\/leagues\/1\/league_id$/);
  });

  it("says under the table and in the column's title that rivals played Free Hit", async () => {
    const body = withLeagues("complete", "complete", "complete");
    const leagues = [played(1, 0), null, played(2, 1)].map((rival_free_hits, i) => ({ league_id: 9001 + i, rival_free_hits }));
    await showStrategy({ ...body, facts: { ...body.facts, leagues } }, leagueNames);
    const first = await screen.findByText(`Invented league 9001: ${ONE_BACK}`);
    expect(first).toHaveClass("text-muted-foreground");
    expect(pointersOf(first)).toEqual(toldAt("/strategies/captaincy/facts/leagues/0"));
    expect(screen.getByText(`Invented league 9003: ${BOTH}`)).toBeVisible();
    expect(screen.getAllByText(/played Free Hit/)).toHaveLength(2);
    const header = screen.getByRole("columnheader", { name: /^Invented league 9001/ });
    expect(within(header).getByTitle(`Invented league 9001. ${ONE_BACK}`)).toHaveTextContent(/^Invented league 9001$/);
    expect(within(table(OPTIONS)).queryByText(/played Free Hit/)).not.toBeInTheDocument();
    expect(within(table(OPTIONS)).getAllByTitle("Invented league 9002")).not.toHaveLength(0);
  });

  it("goes by the ID of a league while the list of names is not there, or is without it", async () => {
    const { unmount } = await showStrategy(withLeagues("complete"));
    expect(headersOf(OPTIONS).slice(7)).toEqual(["League 9001 ML-EO"]);
    unmount();
    const four = withLeagues("complete", "complete", "complete", "complete");
    await showStrategy(four, leagueNames);
    await screen.findByRole("columnheader", { name: /^Invented league 9001/ });
    expect(headersOf(OPTIONS).at(-1)).toBe("League 9004 ML-EO");
  });

  it.each<[CurrentCaptain["ineligible_reason"], string]>([
    ["bench", "on your bench"],
    ["status_i", "injured"],
    ["status_s", "suspended"],
    ["status_u", "unavailable"],
    ["status_n", "not in their team’s squad list"],
    ["blank", "without a fixture in gameweek 13"],
  ])("says why my captain is not an option: %s", async (ineligible_reason, words) => {
    await showStrategy(withCaptain({ ineligible_reason }));
    expect(screen.getByText(reads(/is not an option/))).toHaveTextContent(
      `Haaland, your GW12 captain, is not an option: ${words}.`,
    );
    expect(namesIn(OPTIONS)).not.toContain("Haaland");
  });

  it("names the gameweek of the squad given back as the captain's", async () => {
    await showStrategy(afterFreeHit(withCaptain({ ineligible_reason: "status_i" })));
    expect(screen.getByText(reads(/is not an option/))).toHaveTextContent(/^Haaland, your GW11 captain, is/);
  });

  it("says when there is nobody to choose from", async () => {
    const body = withFacts(captaincyExample, { options: [], options_count: 0 });
    const summary = "No player in your starting XI is available to captain.";
    await showStrategy({ ...body, verdict: { ...body.verdict, outcome: "not_applicable", summary } });
    expect(screen.getByText("Not applicable")).toBeVisible();
    expect(screen.getByText(summary)).toBeVisible();
    expect(screen.getByText(reads("There are no captain options for gameweek 13."))).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("template players", () => {
  it("shows who I own and who I lack, with FPL's ownership", async () => {
    await showStrategy(templateExample);
    const { owned, lacking } = templateExample.facts;
    expect(document.body).toHaveTextContent("A template player is owned by at least 25.0% of all managers.");
    expect(namesIn("You own 7 of 15")).toEqual(owned.map(({ web_name }) => web_name));
    expect(namesIn("You lack 8")).toEqual(lacking.map(({ web_name }) => web_name));
    const row = rowOf("You own 7 of 15", "Haaland");
    expect(within(row).getByRole("rowheader")).toHaveTextContent("Haaland MCI FWD");
    expect(within(row).getByRole("cell")).toHaveTextContent("75.4%");
    expect(share(row)).toBeCloseTo(0.754);
    expect(share(rowOf("You lack 8", "Konsa"))).toBeCloseTo(0.251);
  });

  it("marks the injured and the benched", async () => {
    await showStrategy(templateExample);
    expect(rowOf("You own 7 of 15", "João Pedro")).toHaveTextContent("João Pedro CHE FWD Bench Injured");
    expect(rowOf("You own 7 of 15", "Verbruggen")).toHaveTextContent("Bench");
    expect(rowOf("You own 7 of 15", "Haaland")).not.toHaveTextContent("Bench");
    expect(rowOf("You lack 8", "Isak")).not.toHaveTextContent("Bench");
  });

  it("says when I own or lack none of them", async () => {
    const { owned, lacking } = templateExample.facts;
    const { unmount } = await showStrategy(
      withFacts(templateExample, { lacking: [], lacking_count: 0, owned: [...owned, ...lacking], owned_count: 15 }),
    );
    expect(section("You lack 0")).toHaveTextContent("You own every template player.");
    unmount();
    const second = await showStrategy(withFacts(templateExample, { owned: [], owned_count: 0 }));
    expect(section("You own 0 of 15")).toHaveTextContent("You own none of them.");
    second.unmount();
    await showStrategy(
      withFacts(templateExample, { owned: [], owned_count: 0, lacking: [], lacking_count: 0, pool_size: 0 }),
    );
    expect(screen.getByText(reads("No player is owned by 25.0% of all managers or more."))).toBeVisible();
    expect(screen.queryByText(/You own every template player/)).not.toBeInTheDocument();
  });

  it("has a short list for each league", async () => {
    // INVENTED league figures.
    const isak = { element_id: 379, web_name: "Isak", team_short_name: "LIV", ml_own_pct: "50.00", status: "a" as const };
    const league: TemplateLeagueFacts = {
      league_id: 9002, league_status: "partial" as const, n_entries: 2, expected_entries: 3,
      threshold: "25.0", pool_size: 4, owned_count: 3, lacking_count: 1, lacking: [isak], rival_free_hits: null,
    };
    const complete = { ...league, league_id: 9001, league_status: "complete" as const, expected_entries: 2, lacking: [], lacking_count: 0, owned_count: 4 };
    await showStrategy(withFacts(templateExample, { leagues: [complete, { ...league, rival_free_hits: played(0, 2) }] }));
    const partial = section("League 9002");
    const note = within(partial).getByText(NOT_STORED);
    expect(note).toHaveClass("text-muted-foreground");
    expect(pointersOf(note)).toEqual(toldAt("/strategies/template/facts/leagues/1"));
    expect(section("League 9001")).not.toHaveTextContent("Free Hit");
    expect(partial).toHaveTextContent("You own 3 of 4 players with at least 25.0% ML-Own.");
    expect(within(partial).getByText(reads("Computed over 2 of 3 entries."))).toHaveClass("text-notice");
    expect(within(partial).getByRole("listitem")).toHaveTextContent("Isak LIV 50.00%");
    expect(within(partial).getByRole("link", { name: "League 9002" })).toHaveAttribute("href", "/leagues/9002");
    expect(section("League 9001")).toHaveTextContent("You lack none.");
    expect(within(section("League 9001")).getByText(reads("Computed over 2 of 2 entries."))).not.toHaveClass("text-notice");
  });

  it("heads each league's list with its name, which is marked as its id", async () => {
    // INVENTED league figures.
    const leagues = [9001, 9002, 9003].map((league_id) => ({
      league_id, league_status: "complete" as const, n_entries: 2, expected_entries: 2,
      threshold: "25.0", pool_size: 4, owned_count: 4, lacking_count: 0, lacking: [], rival_free_hits: null,
    }));
    await showStrategy(withFacts(templateExample, { leagues }), leagueNames);
    await screen.findByRole("region", { name: "Invented league 9001" });
    for (const [i, { league_id }] of leagues.entries()) {
      const link = within(section(`Invented league ${league_id}`)).getByRole("link", { name: `Invented league ${league_id}` });
      expect(link).toHaveAttribute("href", `/leagues/${league_id}`);
      expect(within(link).getByTitle(`Invented league ${league_id}`)).toHaveAttribute(
        "data-fact", `/strategies/template/facts/leagues/${i}/league_id`,
      );
    }
  });

  it("says that league lists are still to come", async () => {
    await showStrategy(templateExample);
    expect(
      screen.getByText("The template of each league appears here once a private league has been analysed."),
    ).toBeVisible();
  });
});

describe("differentials", () => {
  const TABLE = "Your 4 differentials";
  const { players } = differentialsExample.facts;

  it("shows each field in the API's order", async () => {
    await showStrategy(differentialsExample);
    expect(document.body).toHaveTextContent("A differential is owned by at most 5.0% of all managers.");
    expect(namesIn(TABLE)).toEqual(["Alysson", "Rudoni", "Branthwaite", "Robertson"]);
    expect(headersOf(TABLE)).toEqual([
      "Player", "Owned by", "Form", "Exp. pts by FPL", "GW13 GW14 GW15 GW16 GW17", "Next 3 avg", "Next 5 avg", "Flags",
    ]);
    const cells = within(rowOf(TABLE, "Alysson")).getAllByRole("cell").map((cell) => cell.textContent);
    expect(cells.slice(0, 3)).toEqual(["Owned by0.9%", "Form7.0", "FPL exp. pts7.0"]);
    expect(cells[3]).toContain("GW13: EVE at home, difficulty 3.");
    expect(cells[3]).toContain("GW17: LEE at home, difficulty 3.");
    expect(cells.slice(4)).toEqual(["Next 32.33", "Next 52.80", "FlagsNone"]);
  });

  it("names the flags, and draws a tough run under its three fixtures", async () => {
    const [first, ...rest] = players;
    const flagged = { ...first!, next3_avg_fdr: "4.00", status: "i" as const, flags: ["not_expected_to_play" as const, "tough_run" as const] };
    await showStrategy(withFacts(differentialsExample, { players: [flagged, ...rest] }));
    const row = rowOf(TABLE, "Alysson");
    expect(within(row).getByText("Not expected to play")).toHaveClass("bg-against");
    expect(within(row).getByText("Tough run")).toHaveClass("bg-against-soft");
    expect(within(row).getByText("Injured")).toBeVisible();
    expect(within(row).getByText("4.00")).toHaveClass("text-against");
    const lines = within(row).getAllByTitle(/^GW/).map((fixture) => fixture.className.includes("after:bg-against"));
    expect(lines).toEqual([true, true, true, false, false]);
    expect(within(rowOf(TABLE, "Rudoni")).getByText("2.67")).not.toHaveClass("text-against");
    expect(rowOf(TABLE, "Rudoni")).not.toHaveTextContent(/Tough run|Not expected/);
  });

  it("puts a dash for what does not exist", async () => {
    const bare = { ...players[0]!, ep_next: null, next3_avg_fdr: null, next5_avg_fdr: null };
    await showStrategy(withFacts(differentialsExample, { players: [bare], count: 1 }));
    const cells = within(rowsOf("Your 1 differential")[0]!).getAllByRole("cell").map((cell) => cell.textContent);
    expect([cells[2], cells[4], cells[5]]).toEqual(["FPL exp. pts–", "Next 3–", "Next 5–"]);
  });

  it("says when I own none", async () => {
    await showStrategy(withFacts(differentialsExample, { players: [], count: 0 }));
    expect(screen.getByText(reads("You own no differentials at 5.0% or less."))).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("fixture swings", () => {
  const TABLE = "Teams whose fixtures swing";
  const harder = {
    team_id: 7, team_short_name: "COV", prev5_avg_fdr: "2.40", next5_avg_fdr: "3.65", delta: "1.25", direction: "harder" as const,
  };

  it("shows each team's two averages and the change", async () => {
    await showStrategy(swingsExample);
    expect(document.body).toHaveTextContent("20 teams compared. A swing is a change of at least 1.0 in average FDR.");
    expect(headersOf(TABLE)).toEqual(["Team", "Previous 5", "Next 5", "Change"]);
    const [row] = rowsOf(TABLE);
    expect(row).toHaveTextContent(/^EVE/);
    expect(within(row!).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "Previous 53.60", "Next 52.60", "Change−1.00 easier",
    ]);
  });

  it("gives easier and harder their own colours and words", async () => {
    await showStrategy(withFacts(swingsExample, { swings: [harder, ...swingsExample.facts.swings], swings_count: 2 }));
    expect(rowsOf(TABLE).map((row) => row.textContent!.slice(0, 3))).toEqual(["COV", "EVE"]);
    const up = within(table(TABLE)).getByText("+1.25 harder");
    expect(up).toHaveClass("text-against");
    expect(up).not.toHaveClass("text-mine");
    const down = within(table(TABLE)).getByText("−1.00 easier");
    expect(down).toHaveClass("text-mine");
    expect(down).not.toHaveClass("text-against");
  });

  it("lists my players on each side", async () => {
    const { unmount } = await showStrategy(swingsExample);
    const good = section("On the right side");
    expect(within(good).getAllByRole("listitem").map((row) => row.textContent)).toEqual([
      "Branthwaite EVE −1.00",
      "Tarkowski EVE Bench −1.00",
    ]);
    expect(within(good).getByRole("link", { name: "Tarkowski" })).toHaveAttribute("href", "/players/229?strategy=fixture_swings");
    expect(section("On the wrong side")).toHaveTextContent("None of your players.");
    unmount();
    const rudoni = { element_id: 183, web_name: "Rudoni", team_short_name: "COV", squad_slot: 10, delta: "1.25" };
    await showStrategy(withFacts(swingsExample, { wrong_side: [rudoni], right_side: [] }));
    expect(within(section("On the wrong side")).getByText("+1.25")).toHaveClass("text-against");
    expect(section("On the right side")).toHaveTextContent("None of your players.");
  });

  it("says when no team swings", async () => {
    await showStrategy(withFacts(swingsExample, { swings: [], swings_count: 0, right_side: [], wrong_side: [] }));
    expect(screen.getByText(reads("No team’s fixtures swing by 1.0 or more."))).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "On the right side" })).not.toBeInTheDocument();
  });
});

describe("chip timing", () => {
  const TABLE = "Your 4 chips";

  it("shows each chip's window and what is left of it", async () => {
    await showStrategy(chipsExample);
    expect(headersOf(TABLE)).toEqual(["Chip", "Can be played", "Gameweeks left"]);
    expect(rowsOf(TABLE).map((row) => row.textContent)).toEqual([
      "Triple CaptainCan be playedGW1 to GW19Gameweeks left7",
      "Bench BoostCan be playedGW1 to GW19Gameweeks left7",
      "Free HitCan be playedGW2 to GW19Gameweeks left7",
      "WildcardCan be playedGW2 to GW19Gameweeks left7",
    ]);
  });

  it("says which chip expires", async () => {
    const [first, ...rest] = chipsExample.facts.chips_available;
    const last = { ...first!, window_stop_gameweek: 13, gameweeks_left: 1, expires_this_gameweek: true };
    await showStrategy(withFacts(chipsExample, { chips_available: [last, ...rest] }));
    expect(rowsOf(TABLE)[0]).toHaveTextContent("1 Expires this gameweek");
    expect(rowsOf(TABLE)[1]).not.toHaveTextContent("Expires");
  });

  it("says when no blank or double gameweek is in sight", async () => {
    await showStrategy(chipsExample);
    const special = section("Blank and double gameweeks");
    expect(special).toHaveTextContent("No blank or double gameweek is scheduled up to GW19.");
    expect(special).toHaveTextContent("Every fixture has a gameweek.");
  });

  it("lists special gameweeks with their teams and my players", async () => {
    const special_gameweeks = [
      { gameweek: 16, kind: "blank" as const, team_short_names: ["ARS", "EVE"], squad_player_ids: [1, 230], squad_player_count: 2 },
      { gameweek: 18, kind: "double" as const, team_short_names: ["LIV"], squad_player_ids: [], squad_player_count: 0 },
    ];
    await showStrategy(withFacts(chipsExample, { special_gameweeks, unscheduled_fixture_count: 1 }));
    const special = section("Blank and double gameweeks");
    expect(within(special).getAllByRole("listitem").map((row) => row.textContent)).toEqual([
      "GW16 blank ARS, EVE 2 of your players: Raya, Branthwaite",
      "GW18 double LIV 0 of your players",
    ]);
    expect(within(special).getByRole("link", { name: "Raya" })).toHaveAttribute("href", "/players/1?strategy=chips");
    expect(special).toHaveTextContent("Scheduled up to GW19. 1 fixture has no gameweek yet.");
  });

  it("says when every chip has been played", async () => {
    await showStrategy(withFacts(chipsExample, { chips_available: [], chips_count: 0, scan_through_gameweek: null }));
    expect(screen.getByText(reads("You have no chips available in gameweek 13."))).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Blank and double gameweeks" })).not.toBeInTheDocument();
  });
});

describe("mini-league tactics", () => {
  it("says how the rivals who played Free Hit are counted", async () => {
    const { unmount } = await showStrategy(withFacts(leagueExample, { rival_free_hits: played(2, 1) }));
    const note = screen.getByText(BOTH);
    expect(note).toHaveClass("text-muted-foreground");
    expect(pointersOf(note)).toEqual(toldAt("/strategies/minileague/facts"));
    unmount();
    await showStrategy(leagueExample);
    expect(screen.queryByText(/played Free Hit/)).not.toBeInTheDocument();
  });

  const gap = () => section("The gap");

  it("shows the gap and what it asks of each gameweek", async () => {
    await showStrategy(leagueExample);
    const shown = within(gap()).getAllByRole("term").map((term) => [term.textContent, term.parentElement!.querySelector("dd")!.textContent]);
    expect(shown).toEqual([
      ["Your rank", "2"],
      ["Your points", "720"],
      ["Leader’s points", "760"],
      ["Behind the leader", "40"],
      ["Gameweeks left", "26"],
      ["Needed per gameweek", "1.54"],
    ]);
    expect(gap()).toHaveTextContent("From 2.0 points per gameweek, chasing means taking risk.");
    expect(screen.getByText(reads("League ownership as of GW12, computed over 2 of 2 entries."))).toBeVisible();
  });

  it("shows my lead when I am the leader, against second place", async () => {
    await showStrategy(
      withFacts(leagueExample, {
        my_rank: 1, my_total: 760, leader_manager_id: 1, i_am_leader: true, gap: 0, lead_over_second: 11,
        points_per_gw_needed: "0.00", compared_against: "second",
      }),
    );
    expect(valueIn(gap(), "Ahead of second place")).toHaveTextContent("11");
    expect(gap()).not.toHaveTextContent(/Behind the leader|Needed per gameweek|taking risk/);
    expect(section("Where you differ from second place")).toBeVisible();
  });

  it("lists the threats as the league screens do, and links there", async () => {
    await showStrategy(leagueExample);
    const threats = section("Biggest rank threats");
    const row = within(threats).getByRole("link", { name: "Isak" }).closest("tr")!;
    expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "ML-Own50.00%", "ML-EO50.00%", "You×0", "Net exposure, pp −50.00",
    ]);
    expect(bar(row)).toHaveAttribute("data-bar", "against");
    expect(within(row).getByRole("link")).toHaveAttribute("href", "/players/379?strategy=minileague&league=9001");
    expect(within(threats).getByRole("link", { name: "See the threat table" })).toHaveAttribute(
      "href", "/leagues/9001?view=threat",
    );
  });

  it("lists where I differ from the leader, and links there", async () => {
    await showStrategy(leagueExample);
    const differ = section("Where you differ from the leader");
    expect(within(differ).getAllByRole("row").slice(1).map((row) => row.textContent?.replace(/\s+/g, ""))).toEqual([
      "AlyssonYou×1Leader×0", "IsakYou×0Leader×1",
    ]);
    expect(within(differ).getByRole("link", { name: "See the differential radar" })).toHaveAttribute("href", "/leagues/9001");
  });

  it("names the gameweek in its league links while the data is stale", async () => {
    await showStrategy({ ...leagueExample, status: "stale", stale: upstreamDown });
    expect(screen.getByRole("link", { name: "See the threat table" })).toHaveAttribute("href", "/leagues/9001?view=threat&gw=12");
  });

  it("claims nothing when the lists are empty", async () => {
    const { unmount } = await showStrategy(withFacts(leagueExample, { rank_threats: [], differentials_vs_leader: [] }));
    expect(section("Biggest rank threats")).toHaveTextContent("No rank threats to show.");
    expect(section("Where you differ from the leader")).toHaveTextContent("No differences to show.");
    unmount();
    await showStrategy(
      withFacts(leagueExample, {
        rank_threats: [], differentials_vs_leader: [], league_status: null, n_entries: null, expected_entries: null,
        i_am_leader: true, compared_against: null,
      }),
    );
    expect(screen.getByText("League ownership has not been worked out for this league yet.")).toBeVisible();
    expect(screen.getByText("You are the only entry in this league.")).toBeVisible();
    expect(gap()).not.toHaveTextContent("Ahead of second place");
  });

  it("says what a partial league is computed over", async () => {
    const body = withFacts(leagueExample, { league_id: 9002, league_status: "partial", n_entries: 2, expected_entries: 3 });
    await showStrategy({ ...body, status: "partial", partial: partial9002 });
    expect(screen.getByText("Invented league 9002 is incomplete.")).toBeVisible();
    expect(screen.getByText(reads("League ownership as of GW12, computed over 2 of 3 entries."))).toHaveClass("text-notice");
  });

  it("without a league says why there is none, and links to the leagues", async () => {
    await showStrategy(needsLeagueExample);
    expect(screen.getByRole("heading", { level: 1, name: "Mini-league tactics, gameweek 13" })).toBeVisible();
    expect(screen.getByText("Needs league data")).toHaveClass("bg-notice-soft");
    expect(screen.getByText(needsLeagueExample.verdict.summary)).toBeVisible();
    const leagues = section("Leagues used");
    expect(leagues).toHaveTextContent("Invented large league skipped — 215 entries exceeds the cap of 100");
    expect(leagues).toHaveTextContent("Invented public league skipped — public league");
    expect(within(leagues).getByRole("link", { name: "See all your leagues" })).toHaveAttribute("href", "/leagues");
    expect(screen.queryByRole("region", { name: "The gap" })).not.toBeInTheDocument();
  });
});

describe("the request and its other answers", () => {
  it("asks for the strategy and league as the address has them", async () => {
    const { fetchMock } = openStrategy({ status: 422, body: apiError("validation_error") }, "a?b", "x&y");
    await screen.findByRole("heading", { level: 1, name: "This address is not valid" });
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/api\/v1\/strategies\/a%3Fb\?league_id=x%26y$/);
  });

  it("shows the stale and partial banners", async () => {
    await showStrategy({ ...captaincyExample, status: "stale", stale: upstreamDown, partial: partial9002 });
    expect(screen.getByText("FPL cannot be reached.")).toBeVisible();
    expect(screen.getByText("League 9002 is incomplete.")).toBeVisible();
  });

  it("names an incomplete league in the banner once the names are there", async () => {
    await showStrategy({ ...captaincyExample, status: "partial", partial: partial9002 }, leagueNames);
    expect(await screen.findByText("Invented league 9002 is incomplete.")).toBeVisible();
  });

  it("shows eight empty rows and three bars of text while it loads", () => {
    openStrategy();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the strategy");
    expect(document.querySelectorAll("[data-placeholder]")).toHaveLength(8);
    expect(section("What it means for you")).not.toHaveTextContent("No explanation");
    expect(screen.getByRole("link", { name: "Strategies" })).toBeVisible();
  });

  it.each([
    [404, "strategy_not_found", { strategy_id: "x" }, "There is no such strategy", "/strategies"],
    [404, "league_not_found", { league_id: 5 }, "You are not in a league with this ID", "/leagues"],
    [404, "league_skipped", { league_id: 9100, skip_reason: "skipped — public league" }, "skipped — public league", "/leagues"],
    [404, "no_league_data", { league_id: 9001, gameweek: 12 }, "No data for this league in gameweek 12", "/leagues"],
    [404, "season_complete", { gameweek: 38 }, "The season is over", "/leagues"],
    [422, "validation_error", { errors: [] }, "This address is not valid", "/"],
  ])("answers %i %s in words with a way on", async (status, code, details, title, href) => {
    openStrategy({ status, body: apiError(code, details) });
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.getByRole("link")).toHaveAttribute("href", href);
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  it.each([
    [404, "no_squad_yet", { reason: "entry_not_ingested" }, "No squad to show yet", /The strategies appear here/],
    [503, "data_not_ready", { what: "x" }, "Your strategies are being built", /tries again in 10 seconds/],
  ])("answers %i %s in words", async (status, code, details, title, body) => {
    openStrategy({ status, body: apiError(code, details), headers: { "Retry-After": "10" } });
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.getByText(body)).toBeVisible();
  });

  it.each([
    ["db_unavailable", { status: 503, body: apiError("db_unavailable") }],
    ["internal_error", { status: 500, body: apiError("internal_error") }],
    ["no answer", "unreachable" as const],
  ])("offers another try after %s", async (_, reply) => {
    openStrategy(reply);
    expect(await screen.findByRole("heading", { level: 1, name: "DeltaXI could not load this page" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });
});
