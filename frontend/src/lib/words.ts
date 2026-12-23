import type { ChipName, LeagueRef, Position, StrategyId } from "./api";

export const CHIPS: Record<ChipName, string> = {
  wildcard: "Wildcard",
  freehit: "Free Hit",
  bboost: "Bench Boost",
  "3xc": "Triple Captain",
};

export const POSITIONS: Record<Position, string> = {
  GKP: "goalkeeper",
  DEF: "defender",
  MID: "midfielder",
  FWD: "forward",
};

/** The API sends the title with a strategy; these are for links that stand elsewhere. */
export const STRATEGIES: Record<StrategyId, string> = {
  template: "Template players",
  differentials: "Differentials",
  fixture_swings: "Fixture swings",
  captaincy: "Captaincy",
  chips: "Chip timing",
  minileague: "Mini-league tactics",
};

export const isStrategy = (id: string | null): id is StrategyId => id !== null && Object.hasOwn(STRATEGIES, id);

/** The leagues whose names are known; undefined until there is a list of them. */
export type NamedLeagues = Pick<LeagueRef, "league_id" | "name">[] | undefined;

/** A league's name, for a place that only has its ID; without the name the ID has to do. */
export const leagueName = (leagues: NamedLeagues, id: number) =>
  leagues?.find(({ league_id }) => league_id === id)?.name ?? `League ${id}`;

/**
 * A sentence of the backend or of Claude, which know a league by its ID alone, with the name in the
 * place of "league {id}". An ID without a known name stays as it is written.
 */
export const withLeagueNames = (text: string, leagues: NamedLeagues) =>
  text.replace(
    /\bleague\s+(\d+)\b(?!\.\d)/gi,
    (written, id) => leagues?.find(({ league_id }) => String(league_id) === id)?.name ?? written,
  );
