import type { ChipName, Position } from "./api";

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
