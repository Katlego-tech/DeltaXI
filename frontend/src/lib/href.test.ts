import { describe, expect, it } from "vitest";
import { backFrom, leagueHref, originOf, playerHref, squadHref, strategyHref } from "./href";

const read = (address: string) => {
  const query = new URL(address, "http://localhost").searchParams;
  return originOf((name) => query.get(name));
};

it("carries the gameweek of the address into every link of a league", () => {
  expect(leagueHref("900", { gw: null })).toBe("/leagues/900");
  expect(leagueHref("900", { view: "threat", gw: "12" })).toBe("/leagues/900?view=threat&gw=12");
  expect(squadHref("900", 102, null)).toBe("/leagues/900/entries/102");
  expect(squadHref("900", 102, "x&y")).toBe("/leagues/900/entries/102?gw=x%26y");
});

it("names the league of a strategy only when it has one", () => {
  expect(strategyHref("captaincy", null)).toBe("/strategies/captaincy");
  expect(strategyHref("minileague", 9001)).toBe("/strategies/minileague?league_id=9001");
});

describe("a player's way back", () => {
  it.each([
    [{ gw: null }, "/players/9008", { href: "/", label: "Report" }],
    [{ gw: "12" }, "/players/9008?gw=12", { href: "/?gw=12", label: "Report" }],
    [{ league: "900", gw: null }, "/players/9008?league=900", { href: "/leagues/900", label: "Differential radar" }],
    [
      { league: "900", view: "threat", gw: "12" },
      "/players/9008?league=900&view=threat&gw=12",
      { href: "/leagues/900?view=threat&gw=12", label: "Threat table" },
    ],
    [
      { league: "900", entry: "102", gw: "12" },
      "/players/9008?league=900&entry=102&gw=12",
      { href: "/leagues/900/entries/102?gw=12", label: "Squad comparison" },
    ],
    [
      { strategy: "captaincy", gw: null },
      "/players/9008?strategy=captaincy",
      { href: "/strategies/captaincy", label: "Captaincy" },
    ],
    [
      { strategy: "minileague", league: "9001", gw: null },
      "/players/9008?strategy=minileague&league=9001",
      { href: "/strategies/minileague?league_id=9001", label: "Mini-league tactics" },
    ],
  ] as const)("from %o", (origin, address, back) => {
    expect(playerHref(9008, origin)).toBe(address);
    expect(backFrom(read(address))).toEqual(back);
  });

  it.each([
    "/players/1?league=//evil.example",
    "/players/1?league=9/../..",
    "/players/1?league=",
    "/players/1?entry=102&view=threat",
    "/players/1?strategy=//evil.example",
    "/players/1?strategy=constructor",
  ])("is the report when the address names no league: %s", (address) => {
    expect(backFrom(read(address))).toEqual({ href: "/", label: "Report" });
  });

  it("ignores an entry or a view it does not know", () => {
    expect(backFrom(read("/players/1?league=900&entry=a%2Fb&view=other")).href).toBe("/leagues/900");
  });
});
