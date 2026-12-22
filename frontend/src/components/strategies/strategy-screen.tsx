"use client";

import { Skeleton, TextSkeleton } from "@/components/shared/skeleton";
import { Section } from "@/components/shared/section";
import { useLeagues } from "@/components/leagues/use-leagues";
import { BackLink } from "@/components/shell/back-link";
import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { PageHead, PageHeadSkeleton, SquadAsOf } from "@/components/shell/page-head";
import { useNarrated } from "@/components/shell/use-narrated";
import { getStrategy } from "@/lib/api";
import { timestamp } from "@/lib/format";
import { squadFrom } from "@/lib/squad";
import { leagueName } from "@/lib/words";
import { SPLIT } from "./split";
import { StrategyFacts } from "./strategy-facts";
import { MEANING, StrategyText } from "./strategy-text";
import { VerdictLine } from "./verdict-line";

interface StrategyScreenProps {
  /** The strategy and league as they stand in the address. */
  id: string;
  leagueId: string | null;
}

/** What does this idea say about my squad? */
export function StrategyScreen({ id, leagueId }: StrategyScreenProps) {
  const { data, error, isFetching, refetch, paused, checkAgain } = useNarrated(["strategy", id, leagueId], (signal) =>
    getStrategy(id, leagueId, signal),
  );
  // Most strategies give their leagues by ID alone.
  const { data: list } = useLeagues();
  if (!data && error) return <ErrorState error={error} subject="strategies" onRetry={refetch} busy={isFetching} />;
  if (!data) {
    return (
      <>
        <BackLink href="/strategies">Strategies</BackLink>
        <PageHeadSkeleton label="Loading the strategy" />
        <div className={SPLIT}>
          <div aria-busy="true">
            {Array.from({ length: 8 }, (_, i) => (
              <div key={i} data-placeholder="" className="flex h-12 items-center gap-8 border-t border-rule">
                <Skeleton className="w-24" />
                <Skeleton className="w-2/5" />
              </div>
            ))}
          </div>
          <Section title={MEANING}>
            <TextSkeleton />
          </Section>
        </div>
      </>
    );
  }
  const { title, gameweek, squad_as_of_gameweek, league, stale } = data;
  const leagues = data.leagues?.leagues ?? list?.leagues;
  const at = `/strategies/${data.strategy_id}/facts`;
  return (
    <>
      <DataBanners
        stale={stale}
        partial={data.partial}
        gameweek={squad_as_of_gameweek}
        leagues={leagues}
      />
      <BackLink href="/strategies">Strategies</BackLink>
      <PageHead
        title={
          <>
            {title}
            {league && ` in ${league.name}`}, gameweek <span data-fact={`/gameweek ${at}/gameweek`}>{gameweek}</span>
          </>
        }
        stamp={`Checked ${timestamp(data.generated_at)}`}
      >
        <SquadAsOf gameweek={squad_as_of_gameweek} from={squadFrom(data)} cited={["", at, "/squad"]} />
      </PageHead>
      <VerdictLine verdict={data.verdict} leagues={leagues} />
      <div className={SPLIT}>
        <StrategyFacts strategy={data} nameOf={(id) => leagueName(leagues, id)} />
        <StrategyText strategy={data} leagues={leagues} paused={paused} onCheckAgain={checkAgain} />
      </div>
    </>
  );
}
