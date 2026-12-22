import type { StrategyId } from "./api";
import { isStrategy, STRATEGIES } from "./words";

export type View = "radar" | "threat";

export const VIEW_TITLES: Record<View, string> = { radar: "Differential radar", threat: "Threat table" };

/** An address with the parts of its query that have a value. */
function withQuery(path: string, parts: Record<string, string | null | undefined>) {
  const query = new URLSearchParams(Object.entries(parts).filter((part): part is [string, string] => part[1] != null));
  return query.size ? `${path}?${query}` : path;
}

/** The address of a league. A gameweek named in the address stays in every link inside the league. */
export const leagueHref = (id: string, { view = "radar", gw }: { view?: View; gw: string | null }) =>
  withQuery(`/leagues/${id}`, { view: view === "threat" ? view : null, gw });

/** My squad beside that of another entry of the league. */
export const squadHref = (leagueId: string, entryId: number | string, gw: string | null) =>
  withQuery(`/leagues/${leagueId}/entries/${entryId}`, { gw });

/** One strategy, for a league when it is about one. */
export const strategyHref = (id: StrategyId, leagueId: number | string | null | undefined) =>
  withQuery(`/strategies/${id}`, { league_id: leagueId?.toString() });

/** The screen a player was opened from: the report, a strategy, or a screen of a league. */
export interface Origin {
  gw: string | null;
  strategy?: StrategyId;
  league?: string;
  view?: View;
  /** The rival, when it was the comparison of two squads. */
  entry?: string;
}

/** The address of a player. It says where the reader came from, so the way back survives a reload. */
export const playerHref = (elementId: number, { strategy, league, entry, view, gw }: Origin) =>
  withQuery(`/players/${elementId}`, { strategy, league, entry, view: view === "threat" ? view : null, gw });

const idOr = (value: string | null) => (value !== null && /^\d+$/.test(value) ? value : undefined);

/** Reads back what `playerHref` wrote. Only whole numbers count as ids, since they become part of a link. */
export function originOf(read: (name: string) => string | null): Origin {
  const gw = read("gw");
  const strategy = read("strategy");
  const league = idOr(read("league"));
  if (isStrategy(strategy)) return { gw: null, strategy, league };
  if (!league) return { gw };
  return { gw, league, entry: idOr(read("entry")), view: read("view") === "threat" ? "threat" : "radar" };
}

export function backFrom({ strategy, league, entry, view = "radar", gw }: Origin) {
  if (strategy) return { href: strategyHref(strategy, league), label: STRATEGIES[strategy] };
  if (!league) return { href: withQuery("/", { gw }), label: "Report" };
  if (entry) return { href: squadHref(league, entry, gw), label: "Squad comparison" };
  return { href: leagueHref(league, { view, gw }), label: VIEW_TITLES[view] };
}

/** A query parameter given twice counts once. */
export const firstOf = (value: string | string[] | undefined) => (Array.isArray(value) ? value[0] : value) ?? null;
