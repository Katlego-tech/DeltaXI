"use client";

import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { PageHead } from "@/components/shell/page-head";
import { timestamp } from "@/lib/format";
import { LeagueTable } from "./league-table";
import { useLeagues } from "./use-leagues";

/** Which of my leagues are analysed, and why the others are not. */
export function LeaguesScreen() {
  const { data, error, isFetching, refetch } = useLeagues();
  if (!data && error) return <ErrorState error={error} subject="leagues" onRetry={refetch} busy={isFetching} />;
  return (
    <>
      {data && (
        <DataBanners stale={data.stale} partial={data.partial} gameweek={data.gameweek} leagues={data.leagues} />
      )}
      <PageHead title="Your leagues" stamp={data && `Checked ${timestamp(data.generated_at)}`}>
        <p className="mt-1 min-h-[21px] text-muted-foreground">
          {data &&
            `Private leagues of up to ${data.size_cap} entries are analysed after each deadline. Standings as of GW${data.gameweek}.`}
        </p>
      </PageHead>
      <LeagueTable response={data} />
    </>
  );
}
