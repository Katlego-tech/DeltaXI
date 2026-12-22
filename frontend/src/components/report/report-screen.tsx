"use client";

import type { ReactNode } from "react";
import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { PageHead, PageHeadSkeleton, SquadAsOf } from "@/components/shell/page-head";
import { useNarrated } from "@/components/shell/use-narrated";
import { getReport } from "@/lib/api";
import { timestamp } from "@/lib/format";
import { squadFrom } from "@/lib/squad";
import { FlagSummary, FlagSummarySkeleton } from "./flag-summary";
import { ReportSummary, ReportSummarySkeleton } from "./report-summary";
import { SquadTable } from "./squad-table";
import { TeamFacts } from "./team-facts";

/** Is my squad fit for the next gameweek? `gw` is the one named in the address, if any. */
export function ReportScreen({ gw }: { gw: string | null }) {
  const {
    data: report,
    error,
    isFetching,
    refetch,
    paused,
    checkAgain,
  } = useNarrated(["report", gw], (signal) => getReport(gw, signal));

  if (report) {
    const { facts, counts, squad_as_of_gameweek } = report;
    return (
      <>
        <DataBanners stale={report.stale} partial={report.partial} gameweek={squad_as_of_gameweek} />
        <PageHead
          title={
            <>
              Gameweek <span data-fact="/gameweek /squad/gameweek">{report.gameweek}</span> report
            </>
          }
          stamp={`Facts built ${timestamp(report.generated_at)}`}
        >
          <SquadAsOf gameweek={squad_as_of_gameweek} from={squadFrom(report)} cited={["", "/squad"]} />
        </PageHead>
        <Brief>
          <ReportSummary report={report} paused={paused} onCheckAgain={checkAgain} />
          <FlagSummary facts={facts} counts={counts} />
          <TeamFacts facts={facts} />
        </Brief>
        <SquadTable facts={facts} gw={gw} />
      </>
    );
  }
  if (error) return <ErrorState error={error} onRetry={refetch} busy={isFetching} />;
  return (
    <>
      <PageHeadSkeleton label="Loading the report" />
      <Brief>
        <ReportSummarySkeleton />
        <FlagSummarySkeleton />
        <TeamFacts />
      </Brief>
      <SquadTable />
    </>
  );
}

/** Summary, flags and team side by side; the summary takes the row above them when there is less room. */
function Brief({ children }: { children: ReactNode }) {
  return (
    <div className="mt-5 mb-[30px] grid gap-[26px] desk:mt-6 desk:mb-8 desk:grid-cols-[minmax(0,1fr)_232px] desk:gap-12 desk:max-side:[&>:first-child]:col-span-full side:grid-cols-[minmax(0,1fr)_396px_232px]">
      {children}
    </div>
  );
}
