import type { ChipName, Position, StrategyId } from "./api";

export const CHIPS: Record<ChipName, string> = {
  wildcard: "Wildcard",
  freehit: "Free hit",
  bboost: "Bench boost",
  "3xc": "Triple captain",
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
