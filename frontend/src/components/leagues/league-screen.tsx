"use client";

import { BackLink } from "@/components/shell/back-link";
import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { FreeHitNote } from "@/components/shell/free-hit-note";
import { PageHead, PageHeadSkeleton } from "@/components/shell/page-head";
import type { LeagueOverviewResponse } from "@/lib/api";
import { timestamp } from "@/lib/format";
import type { Origin, View } from "@/lib/href";
import { LeaderComparison } from "./leader-comparison";
import { LeagueTabs } from "./league-tabs";
import { Radar } from "./radar";
import { ThreatTable } from "./threat-table";
import { useOverview } from "./use-leagues";

interface LeagueScreenProps {
  /** The league and gameweek as they stand in the address. */
  id: string;
  gw: string | null;
  view: View;
}

/** Which players separate me from this league, and who hurts my rank most? */
export function LeagueScreen({ id, gw, view }: LeagueScreenProps) {
  const { data: overview, error, isFetching, refetch } = useOverview(id, gw);
  const from: Origin = { league: id, view, gw };
  if (!overview && error) return <ErrorState error={error} subject="leagues" onRetry={refetch} busy={isFetching} />;
  return (
    <>
      {overview && (
        <DataBanners
          stale={overview.stale}
          partial={overview.partial}
          gameweek={overview.gameweek}
          leagues={[overview.league]}
        />
      )}
      <BackLink href="/leagues">Leagues</BackLink>
      {overview ? <Head {...overview} /> : <PageHeadSkeleton label="Loading the league" />}
      <LeagueTabs id={id} view={view} gw={gw} />
      {view === "threat" ? (
        <ThreatTable overview={overview} from={from} />
      ) : (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-8 side:grid-cols-[minmax(0,1fr)_316px] side:gap-14">
          <Radar overview={overview} from={from} />
          <LeaderComparison id={id} gw={gw} from={from} />
        </div>
      )}
    </>
  );
}

const Head = ({ league, gameweek, n_entries, expected_entries, computed_at }: LeagueOverviewResponse) => (
  <PageHead title={league.name} stamp={`Computed ${timestamp(computed_at)}`}>
    <p className="mt-1 text-muted-foreground">
      GW{gameweek}, computed over {n_entries} of {expected_entries} entries.
    </p>
    <FreeHitNote gameweek={gameweek} />
  </PageHead>
);
