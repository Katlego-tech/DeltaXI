import type { MiniLeagueFacts as LeagueFacts, SquadFacts, StrategyDetailResponse } from "@/lib/api";
import type { Origin } from "@/lib/href";
import { CaptaincyFacts } from "./captaincy-facts";
import { ChipsFacts } from "./chips-facts";
import { DifferentialsFacts } from "./differentials-facts";
import { FixtureSwingsFacts } from "./fixture-swings-facts";
import { LeaguesUsed } from "./leagues-used";
import { MiniLeagueFacts } from "./minileague-facts";
import { TemplateFacts } from "./template-facts";

/** What every facts block gets. */
export interface FactsProps<Facts> {
  facts: Facts;
  squad: SquadFacts;
  /** The pointer of the facts. */
  at: string;
  /** This screen, for the way back from a player. */
  from: Origin;
  /** The gameweek that links into a league have to name, if any. */
  gw: string | null;
  /** What a league goes by. */
  nameOf: (leagueId: number) => string;
}

interface StrategyFactsProps extends Pick<FactsProps<unknown>, "nameOf"> {
  strategy: StrategyDetailResponse;
}

/** The facts behind the verdict, in the strategy's own form. */
export function StrategyFacts({ strategy, nameOf }: StrategyFactsProps) {
  const { strategy_id, facts, verdict, squad_facts, league, leagues, stale, squad_as_of_gameweek } = strategy;
  const shared = {
    squad: squad_facts,
    at: `/strategies/${strategy_id}/facts`,
    from: { gw: null, strategy: strategy_id, league: league ? String(league.league_id) : undefined },
    // Last good data can be of an earlier gameweek than the one a league opens on by itself.
    gw: stale && String(squad_as_of_gameweek),
    nameOf,
  };
  switch (facts.strategy_id) {
    case "template":
      return <TemplateFacts facts={facts} {...shared} />;
    case "differentials":
      return <DifferentialsFacts facts={facts} {...shared} />;
    case "fixture_swings":
      return <FixtureSwingsFacts facts={facts} {...shared} />;
    case "captaincy":
      return <CaptaincyFacts facts={facts} {...shared} />;
    case "chips":
      return <ChipsFacts facts={facts} {...shared} />;
    case "minileague":
      // The two kinds of mini-league facts share their id; the outcome tells them apart.
      return verdict.outcome === "needs_league_data" ? (
        <LeaguesUsed leagues={leagues?.leagues ?? []} gameweek={squad_as_of_gameweek} stale={stale !== null} />
      ) : (
        <MiniLeagueFacts facts={facts as LeagueFacts} {...shared} />
      );
  }
}
