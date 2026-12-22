"use client";

import { BackLink } from "@/components/shell/back-link";
import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { PageHead, PageHeadSkeleton } from "@/components/shell/page-head";
import { useApi } from "@/components/shell/use-api";
import { getPlayer, type PlayerResponse } from "@/lib/api";
import { timestamp } from "@/lib/format";
import { backFrom, type Origin } from "@/lib/href";
import { FIRST_BENCH_SLOT } from "@/lib/squad";
import { POSITIONS } from "@/lib/words";
import { PlayerFactsList } from "./player-facts";
import { PlayerFixtures } from "./player-fixtures";
import { PlayerLeagues } from "./player-leagues";

interface PlayerScreenProps {
  /** The player as the address names them. */
  elementId: string;
  /** The screen the player was opened from. */
  from: Origin;
}

/** What is this player worth to me, and who else has them? */
export function PlayerScreen({ elementId, from }: PlayerScreenProps) {
  const { data, error, isFetching, refetch } = useApi(["player", elementId], (signal) => getPlayer(elementId, signal));
  if (!data && error) return <ErrorState error={error} subject="player" onRetry={refetch} busy={isFetching} />;
  const back = backFrom(from);
  return (
    <>
      {data && (
        <DataBanners
          stale={data.stale}
          partial={data.partial}
          gameweek={data.squad_as_of_gameweek}
          leagues={data.leagues.map(({ league }) => league)}
        />
      )}
      <BackLink href={back.href}>{back.label}</BackLink>
      {data ? <Head {...data} /> : <PageHeadSkeleton label="Loading the player" />}
      <div className="mt-8 grid grid-cols-[minmax(0,1fr)] gap-8 side:grid-cols-[minmax(0,1fr)_440px] side:gap-14">
        <PlayerFixtures response={data} />
        <PlayerFactsList player={data?.player} />
      </div>
      <PlayerLeagues response={data} />
    </>
  );
}

function Head(response: PlayerResponse) {
  const { player, generated_at, squad_as_of_gameweek } = response;
  return (
    <PageHead title={`${player.first_name} ${player.second_name}`} stamp={`Player data from ${timestamp(generated_at)}`}>
      <p className="mt-1 text-muted-foreground">
        {`${player.team_name}, ${POSITIONS[player.position]}. ${placeOf(response)} at the GW${squad_as_of_gameweek} deadline.`}
      </p>
    </PageHead>
  );
}

/** Without a stored report the player's slot is not known, only that they are one of my fifteen. */
function placeOf({ in_my_squad, squad_facts }: PlayerResponse) {
  if (!in_my_squad) return "Not in your squad";
  if (!squad_facts) return "In your squad";
  const { squad_slot, is_captain, is_vice_captain } = squad_facts;
  const armband = is_captain ? " as captain" : is_vice_captain ? " as vice-captain" : "";
  return `${squad_slot < FIRST_BENCH_SLOT ? "In your starting XI" : "On your bench"}${armband}`;
}
