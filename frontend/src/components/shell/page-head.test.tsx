import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { withoutSquadFrom } from "@/test/free-hit";
import { playerExample, showPlayer } from "@/test/player";
import { reportExample, showReport } from "@/test/report";
import { captaincyExample, listExample, showStrategies, showStrategy, withFacts } from "@/test/strategies";

const { facts } = captaincyExample;
const captainOut = withFacts(captaincyExample, {
  captain: { ...facts.captain, rank: null, eligible: false, ineligible_reason: "status_i" },
});

describe("an answer without the gameweek the squad is from", () => {
  it.each<[string, () => Promise<unknown>]>([
    ["report", () => showReport(withoutSquadFrom(reportExample))],
    ["strategies", () => showStrategies(withoutSquadFrom(listExample))],
    ["strategy", () => showStrategy(withoutSquadFrom(captainOut))],
    ["player", () => showPlayer(withoutSquadFrom(playerExample))],
  ])("reads on the %s as a squad of the last gameweek", async (screenName, show) => {
    await show();
    expect(document.body).toHaveTextContent("GW12 deadline");
    expect(document.body).not.toHaveTextContent(/undefined|Free Hit in GW/);
    if (screenName === "report") expect(screen.getByRole("table", { name: "Your squad as of the GW12 deadline" })).toBeVisible();
    if (screenName === "strategy") expect(document.body).toHaveTextContent("your GW12 captain");
  });
});
