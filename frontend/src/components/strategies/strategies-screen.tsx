"use client";

import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { PageHead, PageHeadSkeleton, SquadAsOf } from "@/components/shell/page-head";
import { useApi } from "@/components/shell/use-api";
import { getStrategies } from "@/lib/api";
import { timestamp } from "@/lib/format";
import { squadFrom } from "@/lib/squad";
import { LeaguesUsed } from "./leagues-used";
import { StrategyList, StrategyListSkeleton } from "./strategy-list";
import { SPLIT } from "./split";

/** Which ideas need something from me this week? */
export function StrategiesScreen() {
  const { data, error, isFetching, refetch } = useApi(["strategies"], getStrategies);
  if (!data && error) return <ErrorState error={error} subject="strategies" onRetry={refetch} busy={isFetching} />;
  if (!data) {
    return (
      <>
        <PageHeadSkeleton label="Loading the strategies" />
        <div className={SPLIT}>
          <StrategyListSkeleton />
        </div>
      </>
    );
  }
  const { gameweek, squad_as_of_gameweek, generated_at, stale, partial, leagues, strategies } = data;
  return (
    <>
      <DataBanners stale={stale} partial={partial} gameweek={squad_as_of_gameweek} leagues={leagues.leagues} />
      <PageHead title={`Strategies for gameweek ${gameweek}`} stamp={`Checked ${timestamp(generated_at)}`}>
        <SquadAsOf gameweek={squad_as_of_gameweek} from={squadFrom(data)} />
      </PageHead>
      <div className={SPLIT}>
        <StrategyList strategies={strategies} leagues={leagues.leagues} />
        <LeaguesUsed leagues={leagues.leagues} gameweek={squad_as_of_gameweek} stale={stale !== null} />
      </div>
    </>
  );
}
