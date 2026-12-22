"use client";

import { useQuery } from "@tanstack/react-query";
import { DataBanners } from "@/components/shell/data-banners";
import { ErrorState } from "@/components/shell/error-state";
import { PageHead, PageHeadSkeleton, SquadAsOf } from "@/components/shell/page-head";
import { useLastError } from "@/components/shell/use-last-error";
import { apiGet, type Envelope, type ISODateTime } from "@/lib/api";
import { timestamp } from "@/lib/format";

type ReportHead = Envelope & { gameweek: number; squad_as_of_gameweek: number; generated_at: ISODateTime };

export default function ReportPage() {
  const report = useQuery({
    queryKey: ["report", null],
    queryFn: ({ signal }) => apiGet<ReportHead>("/report", signal),
  });
  const error = useLastError(report);

  if (report.data) {
    const { data } = report;
    return (
      <>
        <DataBanners stale={data.stale} partial={data.partial} gameweek={data.squad_as_of_gameweek} />
        <PageHead title={`Gameweek ${data.gameweek} report`} stamp={`Facts built ${timestamp(data.generated_at)}`}>
          <SquadAsOf gameweek={data.squad_as_of_gameweek} />
        </PageHead>
      </>
    );
  }
  if (error) return <ErrorState error={error} onRetry={() => void report.refetch()} busy={report.isFetching} />;
  return <PageHeadSkeleton label="Loading the report" />;
}
