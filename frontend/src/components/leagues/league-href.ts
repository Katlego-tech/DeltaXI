export type View = "radar" | "threat";

/** The address of a league. A gameweek named in the address stays in every link inside the league. */
export function leagueHref(id: string, { view = "radar", gw }: { view?: View; gw: string | null }) {
  const query = new URLSearchParams();
  if (view === "threat") query.set("view", view);
  if (gw !== null) query.set("gw", gw);
  return `/leagues/${id}${query.size ? `?${query}` : ""}`;
}
