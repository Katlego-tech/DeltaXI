"use client";

import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useId } from "react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { API_BASE_URL, getHealth, UnreachableError, type HealthResponse, type RefreshInfo } from "@/lib/api";
import { timestamp } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useLastError } from "./use-last-error";

const REFRESH_MS = 60_000;

type Tone = "good" | "notice" | "waiting";

const DOT: Record<Tone, string> = {
  good: "rounded-full bg-mine",
  notice: "rounded-[1px] bg-notice",
  waiting: "rounded-full bg-neutral-mark",
};

/** First match wins. A missing Claude key never changes the badge. */
function badgeFor(health: HealthResponse | undefined, error: Error | null): { tone: Tone; words: string } {
  if (error) return { tone: "notice", words: "DeltaXI is offline" };
  if (!health) return { tone: "waiting", words: "Checking FPL data" };
  if (health.degraded.includes("db")) return { tone: "notice", words: "Database down" };
  if (health.degraded.includes("redis")) return { tone: "notice", words: "Cache down" };
  if (health.upstream === "down") return { tone: "notice", words: "FPL cannot be reached" };
  // Everything can be up before the first refresh; "up to date" would then be untrue.
  if (!health.refresh?.reference.last_success_at) return { tone: "notice", words: "No FPL data loaded yet" };
  return { tone: "good", words: "FPL data up to date" };
}

function useHealth(): UseQueryResult<HealthResponse> {
  return useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => getHealth(signal),
    refetchInterval: REFRESH_MS,
    retry: false,
  });
}

export function HealthBadge() {
  const query = useHealth();
  const error = useLastError(query);
  const { tone, words } = badgeFor(query.data, error);
  const titleId = useId();
  return (
    <Popover>
      <PopoverTrigger className="narrow inline-flex h-11 items-center gap-[7px] rounded-chip desk:h-8">
        <span aria-hidden="true" className={cn("size-2 shrink-0", DOT[tone])} />
        {words}
      </PopoverTrigger>
      <PopoverContent aria-labelledby={titleId}>
        <h2 id={titleId} className="role-section mb-2">
          Data health
        </h2>
        <HealthDetails health={query.data} error={error} />
      </PopoverContent>
    </Popover>
  );
}

function HealthDetails({ health, error }: { health: HealthResponse | undefined; error: Error | null }) {
  if (error) {
    return (
      <p>
        {error instanceof UnreachableError
          ? `The backend at ${API_BASE_URL} did not answer.`
          : `The backend at ${API_BASE_URL} answered with an error.`}{" "}
        It is asked again every minute.
      </p>
    );
  }
  if (!health) return <p>Waiting for the backend to answer.</p>;
  return (
    <>
      <dl>
        <Row label="Database" value={health.db === "ok" ? "Working" : "Down"} />
        <Row label="Cache" value={health.redis === "ok" ? "Working" : "Down"} />
        <Row label="FPL" value={health.upstream === "ok" ? "No outage seen" : "Cannot be reached"} />
      </dl>
      {health.claude === "missing" && <p className="mt-2">Written summaries are off: no Anthropic key</p>}
      {health.refresh && (
        <>
          <h3 className="mt-4 mb-1 font-semibold">Last loaded from FPL</h3>
          <dl>
            <RefreshRow label="Players and fixtures" run={health.refresh.reference} />
            <RefreshRow label="Your squad" run={health.refresh.entry} />
            <RefreshRow label="Leagues" run={health.refresh.league} />
          </dl>
        </>
      )}
    </>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="narrow text-right font-semibold">{value}</dd>
    </div>
  );
}

const RUN_NOTES = {
  pending: "A refresh is waiting to start",
  running: "A refresh is running now",
  partial: "The last refresh was incomplete",
  failed: "The last refresh failed",
} as const;

function RefreshRow({ label, run }: { label: string; run: RefreshInfo }) {
  const status = run.last_run_status;
  return (
    <>
      <Row label={label} value={run.last_success_at ? timestamp(run.last_success_at) : "Never"} />
      {status && status !== "complete" && (
        <div className="pb-1 text-small text-notice">
          <dt>{RUN_NOTES[status]}</dt>
          {run.last_error && <dd>{run.last_error}</dd>}
        </div>
      )}
    </>
  );
}
