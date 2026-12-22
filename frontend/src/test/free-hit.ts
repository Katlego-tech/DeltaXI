import meExample from "@/lib/__fixtures__/me.json";
import type { MeResponse } from "@/lib/api";

const me = meExample as unknown as MeResponse;

/** Constructed: Free Hit in GW12, the last gameweek, so the squad is the one of GW11 again. */
export const FREE_HIT = { squad_from_gameweek: 11 };
export const afterFreeHit = <Body extends object>(body: Body): Body => ({
  ...body,
  ...FREE_HIT,
  ...("facts" in body && { facts: { ...(body.facts as object), ...FREE_HIT } }),
});
export const playedFreeHit: MeResponse = { ...me, entry: { ...me.entry, active_chip: "freehit" } };

export const GIVEN_BACK =
  "You played Free Hit in GW12, so this is your GW11 squad, which FPL has given back to you. " +
  "Transfers since the GW12 deadline are not visible to DeltaXI.";
export const LEAGUE_NOTE =
  "Your squad here is your GW12 Free Hit squad. FPL has since given back your earlier squad; " +
  "the report and the strategies use that one.";

/** What a backend from before the field existed sends. */
export function withoutSquadFrom<Body extends object>(body: Body): Body {
  const text = JSON.stringify(body, (key, value: unknown) => (key === "squad_from_gameweek" ? undefined : value));
  return JSON.parse(text) as Body;
}
