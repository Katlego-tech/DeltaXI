import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ChipName } from "@/lib/api";
import { upstreamDown } from "@/test/leagues";
import { LEAGUE_NOTE, playedFreeHit } from "@/test/free-hit";
import { apiError } from "@/test/render";
import {
  nothingShared,
  openSquads,
  showSquads,
  squadExample,
  swapped,
  withMyPick,
  withRivalPick,
} from "@/test/squad";

const mine = () => screen.getByRole("table", { name: "Invented entry A (you)" });
const theirs = () => screen.getByRole("table", { name: "Invented entry B" });
const row = (table: HTMLElement, name: string) => within(table).getByRole("row", { name: new RegExp(`^${name}\\b`) });
const names = (table: HTMLElement) => within(table).getAllByRole("link").map((link) => link.textContent);
const lines = () => [...document.querySelectorAll<SVGPathElement>("[data-line]")];
const line = (id: number) => document.querySelector<SVGPathElement>(`[data-element="${id}"]`)!;

describe("the head", () => {
  it("names the league, the rival, the gameweek and when the picks were stored", async () => {
    await showSquads();
    expect(screen.getByText("Invented league 900, squads at the GW12 deadline. 12 players are in both.")).toBeVisible();
    expect(screen.getByText("Picks stored 29 Nov, 19:51 UTC")).toBeVisible();
    expect(screen.getByRole("link", { name: "Invented league 900" })).toHaveAttribute("href", "/leagues/900");
  });

  it("says that my squad here is the one of my Free Hit", async () => {
    const { unmount } = await showSquads(squadExample, null, playedFreeHit);
    expect(await screen.findByText(LEAGUE_NOTE)).toBeVisible();
    unmount();
    // The chip is of GW12; another gameweek of the address has its own squad.
    const { fetchMock } = await showSquads({ ...squadExample, gameweek: 11 }, "11", playedFreeHit);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/Free Hit squad/)).not.toBeInTheDocument();
  });

  it("counts one shared player, and none", async () => {
    const { unmount } = await showSquads({ ...squadExample, shared_element_ids: [9001] });
    expect(screen.getByText(/1 player is in both\.$/)).toBeVisible();
    unmount();
    await showSquads(nothingShared);
    expect(screen.getByText(/No player is in both\.$/)).toBeVisible();
    expect(lines()).toHaveLength(0);
  });

  it("carries the gameweek of the address to the API and to every link", async () => {
    const { fetchMock } = await showSquads(squadExample, "12");
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/api\/v1\/leagues\/900\/entries\/102\/squad\?gw=12$/);
    expect(screen.getByRole("link", { name: "Invented league 900" })).toHaveAttribute("href", "/leagues/900?gw=12");
    expect(within(mine()).getByRole("link", { name: "P01" })).toHaveAttribute(
      "href",
      "/players/9001?league=900&entry=102&gw=12",
    );
  });

  it("explains the lines", async () => {
    await showSquads();
    const key = [
      ["Same multiplier", "stroke-neutral-mark"],
      ["Yours counts for more", "stroke-mine"],
      ["Theirs counts for more", "stroke-against"],
    ] as const;
    for (const [words, stroke] of key) {
      expect(screen.getByText(words).querySelector("path")).toHaveClass(stroke);
    }
  });
});

describe("the two entries", () => {
  it("shows each manager, rank, points and that no chip was played", async () => {
    await showSquads();
    expect(screen.getByText("Invented manager A, rank 3, 690 points. No chip played")).toBeVisible();
    expect(screen.getByText("Invented manager B, rank 1, 702 points. No chip played")).toBeVisible();
  });

  it.each<[ChipName, string]>([
    ["wildcard", "Wildcard played"],
    ["freehit", "Free Hit played"],
    ["bboost", "Bench Boost played"],
    ["3xc", "Triple Captain played"],
  ])("names the chip %s on the side that played it", async (active_chip, words) => {
    await showSquads({ ...squadExample, rival: { ...squadExample.rival, active_chip } });
    expect(screen.getByText(`Invented manager B, rank 1, 702 points. ${words}`)).toBeVisible();
    expect(screen.getByText("Invented manager A, rank 3, 690 points. No chip played")).toBeVisible();
  });

  it("shows a name as text, whatever is in it", async () => {
    const entry_name = '<img src=x onerror="alert(1)">';
    await showSquads({ ...squadExample, rival: { ...squadExample.rival, entry_name } });
    expect(screen.getByRole("heading", { level: 2, name: entry_name })).toBeVisible();
    expect(document.querySelector("img")).toBeNull();
  });
});

describe("the squads", () => {
  it("lists mine first and both in slot order, the bench from slot 12", async () => {
    await showSquads();
    expect(screen.getAllByRole("table")).toEqual([mine(), theirs()]);
    expect(names(mine())).toEqual(squadExample.my_picks.map(({ web_name }) => web_name));
    expect(names(theirs())).toEqual(squadExample.rival_picks.map(({ web_name }) => web_name));
    for (const table of [mine(), theirs()]) {
      const [eleven, bench] = ["Starting XI", "Bench"].map((name) =>
        within(within(table).getByRole("rowheader", { name }).closest("tbody")!).getAllByRole("link"),
      );
      expect([eleven?.length, bench?.length]).toEqual([11, 4]);
    }
  });

  it("shows a player's team, position and multiplier", async () => {
    await showSquads();
    expect(row(mine(), "P08")).toHaveTextContent("INV MID");
    expect(within(row(mine(), "P08")).getByText("×2")).toBeInTheDocument();
    expect(within(row(theirs(), "P08")).getByText("×1")).toBeInTheDocument();
    expect(within(row(mine(), "P12")).getByText("×0")).toBeInTheDocument();
  });

  it("puts the armband on the captain and the vice-captain of each side, and on nobody else", async () => {
    await showSquads();
    const armbands = (table: HTMLElement) =>
      within(table).getAllByRole("img").map((img) => [img.getAttribute("aria-label"), img.closest("tr")!.textContent!.slice(0, 3)]);
    expect(armbands(mine())).toEqual([["Captain", "P08"], ["Vice-captain", "P10"]]);
    expect(armbands(theirs())).toEqual([["Vice-captain", "P01"], ["Captain", "P16"]]);
  });

  it("marks a triple captain", async () => {
    await showSquads(withRivalPick("P16", { multiplier: 3 }));
    expect(within(row(theirs(), "P16")).getByRole("img", { name: "Triple Captain" })).toHaveTextContent("TC");
    expect(within(row(theirs(), "P16")).getByText("×3")).toBeInTheDocument();
  });

  it("tags the players only one of us has", async () => {
    await showSquads();
    const tagged = (table: HTMLElement, tag: string) =>
      within(table).queryAllByText(tag).map((element) => element.closest("tr")!.textContent!.slice(0, 3));
    expect(tagged(mine(), "Only you")).toEqual(["P09", "P14", "P15"]);
    expect(tagged(theirs(), "Only them")).toEqual(["P16", "P17", "P19"]);
    expect(tagged(mine(), "Only them")).toEqual([]);
    expect(tagged(theirs(), "Only you")).toEqual([]);
    for (const tag of within(mine()).getAllByText("Only you")) expect(tag).toHaveClass("bg-mine-soft", "text-mine");
    for (const tag of within(theirs()).getAllByText("Only them")) {
      expect(tag).toHaveClass("bg-against-soft", "text-against-ink");
    }
  });

  it("says in a row's name what its line shows", async () => {
    await showSquads();
    expect(row(mine(), "P08")).toHaveAccessibleName("P08 INV MID Captain in both squads, you ×2, them ×1");
    expect(row(theirs(), "P08")).toHaveAccessibleName("P08 INV MID in both squads, you ×2, them ×1");
    expect(row(theirs(), "P12")).toHaveAccessibleName("P12 INV MID in both squads, you ×0, them ×1");
    expect(row(mine(), "P09")).toHaveAccessibleName("P09 INV MID Only you ×1");
    expect(row(theirs(), "P16")).toHaveAccessibleName("P16 INV MID Captain Only them ×2");
  });
});

describe("the lines", () => {
  const kinds = () => Object.fromEntries(lines().map((path) => [path.dataset.element, path.dataset.line]));

  it("joins every shared player and is decoration only", async () => {
    await showSquads();
    expect(Object.keys(kinds()).map(Number).sort()).toEqual(squadExample.shared_element_ids);
    expect(lines()[0]!.closest("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("is pine where mine counts for more, cerise where theirs does, thin where they are equal", async () => {
    await showSquads();
    expect(kinds()).toMatchObject({ 9004: "mine", 9008: "mine", 9012: "against", 9001: "same", 9013: "same" });
    expect(line(9008)).toHaveClass("stroke-mine", "[stroke-width:3px]");
    expect(line(9012)).toHaveClass("stroke-against", "[stroke-width:3px]");
    expect(line(9001)).toHaveClass("stroke-neutral-mark");
    expect(line(9001)).not.toHaveClass("[stroke-width:3px]");
  });

  it("changes sides when the squads do", async () => {
    await showSquads(swapped);
    expect(kinds()).toMatchObject({ 9004: "against", 9008: "against", 9012: "mine", 9001: "same" });
  });

  it("follows the multipliers and not the armband", async () => {
    await showSquads(withMyPick("P08", { multiplier: 1 }));
    expect(kinds()).toMatchObject({ 9008: "same" });
  });

  it("runs from my slot to theirs, over the bench heading", async () => {
    await showSquads();
    // 17 equal rows: a heading, slots 1 to 11, a heading, slots 12 to 15. P04 is my 4 and their 15.
    expect(line(9004).closest("svg")).toHaveAttribute("viewBox", "0 0 100 17");
    expect(line(9004)).toHaveAttribute("d", "M0 4.5C40 4.5 60 16.5 100 16.5");
    expect(line(9012)).toHaveAttribute("d", "M0 13.5C40 13.5 60 9.5 100 9.5");
  });
});

describe("the condition of the data", () => {
  it("shows no banner for complete data, and says when it is stale", async () => {
    const { unmount } = await showSquads();
    expect(screen.queryByText(/FPL cannot be reached/)).not.toBeInTheDocument();
    unmount();
    await showSquads({ ...squadExample, status: "stale", stale: upstreamDown });
    expect(screen.getByText("FPL cannot be reached.")).toBeVisible();
    expect(mine()).toBeVisible();
  });

  it("shows two empty squads of 15 and no lines while it loads", () => {
    openSquads();
    expect(screen.getByRole("status")).toHaveTextContent("Loading both squads");
    const tables = screen.getAllByRole("table");
    expect(tables).toHaveLength(2);
    for (const table of tables) {
      expect(table).toHaveAttribute("aria-busy", "true");
      expect(within(table).getAllByRole("cell")).toHaveLength(15);
    }
    expect(lines()).toHaveLength(0);
    expect(screen.getByRole("link", { name: "League" })).toHaveAttribute("href", "/leagues/900");
  });

  it.each([
    [404, "entry_not_in_league", { league_id: 900, entry_id: 102 }, "That entry is not in this league", "/leagues/900?gw=12"],
    [
      409,
      "comparison_target_missing_picks",
      { league_id: 900, gameweek: 12, entry_id: 102, compared_against: "entry" },
      "Entry 102’s picks were not stored for gameweek 12",
      "/leagues/900?gw=12",
    ],
    [404, "league_not_found", { league_id: 900 }, "You are not in a league with this ID", "/leagues"],
    [404, "league_skipped", { skip_reason: "skipped — public league" }, "skipped — public league", "/leagues"],
    [404, "no_league_data", { league_id: 900, gameweek: 12 }, "No data for this league in gameweek 12", "/leagues"],
    [404, "my_picks_missing", { gameweek: 12 }, "Your own picks for gameweek 12 are missing", "/leagues"],
    [422, "validation_error", { errors: [] }, "This address is not valid", "/"],
  ])("answers %i %s in words, with a way on and no squad", async (status, code, details, title, href) => {
    openSquads({ status, body: apiError(code, details) }, "12");
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.getByRole("link")).toHaveAttribute("href", href);
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it.each([
    ["db_unavailable", { status: 503, body: apiError("db_unavailable") }],
    ["internal_error", { status: 500, body: apiError("internal_error") }],
    ["no answer", "unreachable" as const],
  ])("offers another try after %s", async (_, reply) => {
    openSquads(reply);
    expect(await screen.findByRole("heading", { level: 1, name: "DeltaXI could not load this page" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });
});
