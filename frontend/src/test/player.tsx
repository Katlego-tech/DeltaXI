import { PlayerScreen } from "@/components/player/player-screen";
import type { PlayerFacts, PlayerLeagueView, PlayerProfile, PlayerResponse } from "@/lib/api";
import type { Origin } from "@/lib/href";
import example from "./fixtures/player.json";
import overlay from "./fixtures/player-leagues.json";
import { mockApi, renderWithQueries } from "./render";

/** A real player, as the endpoint serves him. Every state below is derived from it. */
export const playerExample = example as unknown as PlayerResponse;
/** The leagues of the invented player P08. */
export const leaguesOfP08 = overlay.leagues as unknown as PlayerLeagueView[];
export const leagueOfP08 = leaguesOfP08[0]!;

export const withProfile = (profile: Partial<PlayerProfile>): PlayerResponse => ({
  ...playerExample,
  player: { ...playerExample.player, ...profile },
});
export const withFacts = (facts: Partial<PlayerFacts>): PlayerResponse => ({
  ...playerExample,
  squad_facts: { ...playerExample.squad_facts!, ...facts },
});

/** Invented league numbers stay away from the real player's name, so P08 takes his place. */
export const inventedPlayer: PlayerResponse = {
  ...withProfile({
    element_id: 9008,
    web_name: "P08",
    first_name: "Invented",
    second_name: "Player 8",
    team_id: 1,
    team_short_name: "INV",
    team_name: "Invented team",
    position: "MID",
  }),
  squad_facts: null,
  leagues: leaguesOfP08,
};
export const withLeague = (league: Partial<PlayerLeagueView>): PlayerResponse => ({
  ...inventedPlayer,
  leagues: [{ ...leagueOfP08, ...league }],
});

const FROM_REPORT: Origin = { gw: null };

export function openPlayer(reply: Parameters<typeof mockApi>[0][string] = { body: playerExample }, from = FROM_REPORT) {
  const fetchMock = mockApi({ "/players/411": reply });
  return { ...renderWithQueries(<PlayerScreen elementId="411" from={from} />), fetchMock };
}

export async function showPlayer(body: PlayerResponse = playerExample, from = FROM_REPORT) {
  const opened = openPlayer({ body }, from);
  await opened.findByRole("heading", { level: 1, name: `${body.player.first_name} ${body.player.second_name}` });
  return opened;
}
