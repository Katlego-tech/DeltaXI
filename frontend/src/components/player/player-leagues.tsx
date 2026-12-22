import Link from "next/link";
import { TEXT_LINK } from "@/components/shared/cell";
import { Section } from "@/components/shared/section";
import { Skeleton } from "@/components/shared/skeleton";
import type { PlayerResponse } from "@/lib/api";
import { PlayerLeague } from "./player-league";

/** Who else has the player, league by league in the API's order. */
export const PlayerLeagues = ({ response }: { response?: PlayerResponse }) => (
  <div className="mt-10">
    <Section title="In your leagues">{response ? <Leagues {...response} /> : <Skeleton className="w-full max-w-lg" />}</Section>
  </div>
);

function Leagues({ leagues, stale }: PlayerResponse) {
  if (leagues.length === 0) {
    return (
      <p className="rounded-control border border-dashed border-input px-4 py-3.5">
        None of your leagues has been analysed yet, so there is no league ownership to show.{" "}
        <Link href="/leagues" className={TEXT_LINK}>
          See your leagues
        </Link>
      </p>
    );
  }
  return (
    <div className="space-y-10 pt-1">
      {leagues.map((view) => (
        // Last good data can be of an earlier gameweek than the one a league opens on by itself.
        <PlayerLeague key={view.league.league_id} view={view} gw={stale && String(view.gameweek)} />
      ))}
    </div>
  );
}
