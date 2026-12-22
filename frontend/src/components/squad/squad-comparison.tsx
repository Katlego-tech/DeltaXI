"use client";

import type { ReactNode } from "react";
import { BackLink } from "@/components/shell/back-link";
import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { FreeHitNote } from "@/components/shell/free-hit-note";
import { PageHead, PageHeadSkeleton } from "@/components/shell/page-head";
import { useApi } from "@/components/shell/use-api";
import { getRivalSquad, type ComparedPick } from "@/lib/api";
import { timestamp } from "@/lib/format";
import { leagueHref, type Origin } from "@/lib/href";
import { LinkKey } from "./link-key";
import { SharedLinks } from "./shared-links";
import { SquadColumn, SquadColumnSkeleton } from "./squad-column";

interface SquadComparisonProps {
  /** The league, the rival's entry and the gameweek as they stand in the address. */
  id: string;
  entryId: string;
  gw: string | null;
}

/** Where does this rival's team differ from mine? */
export function SquadComparison({ id, entryId, gw }: SquadComparisonProps) {
  const { data, error, isFetching, refetch } = useApi(["rival-squad", id, entryId, gw], (signal) =>
    getRivalSquad(id, entryId, gw, signal),
  );
  const league = leagueHref(id, { gw });
  if (!data && error) return <ErrorState error={error} subject="leagues" gw={gw} onRetry={refetch} busy={isFetching} />;
  if (!data) {
    return (
      <>
        <BackLink href={league}>League</BackLink>
        <PageHeadSkeleton label="Loading both squads" />
        <LinkKey />
        <Columns>
          <SquadColumnSkeleton side="mine" />
          <SquadColumnSkeleton side="theirs" />
        </Columns>
      </>
    );
  }
  const { my_picks, rival_picks, rival, me } = data;
  const from: Origin = { league: id, entry: entryId, gw };
  return (
    <>
      <DataBanners stale={data.stale} partial={data.partial} gameweek={data.gameweek} leagues={[data.league]} />
      <BackLink href={league}>{data.league.name}</BackLink>
      <PageHead title={`You and ${rival.entry_name}`} stamp={`Picks stored ${timestamp(data.generated_at)}`}>
        <p className="mt-1 text-muted-foreground">
          {`${data.league.name}, squads at the GW${data.gameweek} deadline. ${inBoth(data.shared_element_ids.length)}`}
        </p>
        <FreeHitNote gameweek={data.gameweek} />
      </PageHead>
      <LinkKey />
      <Columns links={<SharedLinks {...data} />}>
        <SquadColumn side="mine" entry={me} picks={my_picks} others={multipliers(rival_picks)} from={from} />
        <SquadColumn side="theirs" entry={rival} picks={rival_picks} others={multipliers(my_picks)} from={from} />
      </Columns>
    </>
  );
}

const inBoth = (count: number) =>
  count === 0 ? "No player is in both." : count === 1 ? "1 player is in both." : `${count} players are in both.`;

const multipliers = (picks: ComparedPick[]) => new Map(picks.map(({ element_id, multiplier }) => [element_id, multiplier]));

/** Two squads with room for the lines between them; on a phone they stand side by side without lines. */
const Columns = ({ links, children }: { links?: ReactNode; children: ReactNode }) => (
  <div className="mt-[22px] grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] grid-rows-[auto_auto] gap-x-3.5 desk:grid-cols-[minmax(0,1fr)_200px_minmax(0,1fr)] desk:gap-x-0 side:grid-cols-[minmax(0,1fr)_320px_minmax(0,1fr)] desk:[&>:nth-child(2)]:col-start-3">
    {children}
    <div className="relative max-desk:hidden desk:col-start-2 desk:row-start-2">{links}</div>
  </div>
);
