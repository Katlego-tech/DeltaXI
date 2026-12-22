import { describe, expect, it } from "vitest";
import { withLeagueNames } from "./words";

/** INVENTED leagues; the odd names are what a reader may call one. */
const leagues = [
  { league_id: 9001, name: "Invented league 9001" },
  { league_id: 9002, name: "Pay $1 (or $&) [a+b]* \\d" },
  { league_id: 90, name: "Short id" },
];

describe("withLeagueNames", () => {
  it.each([
    ["within a sentence", "You are 9 points behind the leader of league 9001 with 26 gameweeks left.", "You are 9 points behind the leader of Invented league 9001 with 26 gameweeks left."],
    ["at its start", "League 9001 (ML-Own at least 25.0): you lack Isak.", "Invented league 9001 (ML-Own at least 25.0): you lack Isak."],
    ["several times, a name with special characters included", "League 9001: none. LEAGUE 9002: none; league 9001 again.", "Invented league 9001: none. Pay $1 (or $&) [a+b]* \\d: none; Invented league 9001 again."],
    ["before punctuation", "You lead league 9001, by league 90.", "You lead Invented league 9001, by Short id."],
  ])("puts the name for the word and its ID: %s", (_, text, named) => {
    expect(withLeagueNames(text, leagues)).toBe(named);
  });

  it.each([
    ["an ID that is not in the list", "League 9003 and league 900 and league 90011."],
    ["a number without the word", "You are 9001 points behind, rank 90 of 9002."],
    ["a word that only ends or begins like it", "Superleague 9001 and leagues 9001."],
    ["a decimal number", "Your average in the league 90.5 is fine."],
  ])("leaves %s", (_, text) => {
    expect(withLeagueNames(text, leagues)).toBe(text);
  });

  it("leaves the text while there is no list", () => {
    expect(withLeagueNames("You lead league 9001.", undefined)).toBe("You lead league 9001.");
  });
});
