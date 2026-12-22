import Link from "next/link";
import type { ReactNode } from "react";
import { ColumnHeader } from "@/components/shared/cell";
import { PlayerLink } from "@/components/shared/player-link";
import { Section } from "@/components/shared/section";
import { Skeleton } from "@/components/shared/skeleton";
import { Button } from "@/components/ui/button";
import { ApiError, type DifferentialsResponse, type EntryRef } from "@/lib/api";
import { integer, multiplier, signedInteger } from "@/lib/format";
import { squadHref, type Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import { useDifferentials } from "./use-leagues";

interface LeaderComparisonProps {
  id: string;
  gw: string | null;
  from: Origin;
}

/** A question of its own: when it fails, the radar beside it stays. */
export function LeaderComparison({ id, gw, from }: LeaderComparisonProps) {
  const { data, error, isFetching, refetch } = useDifferentials(id, gw);
  const against = data?.compared_against ?? (error instanceof ApiError ? error.details.compared_against : undefined);
  const leading = against === "second";
  return (
    <Section title={leading ? "You lead this league" : "You against the leader"}>
      {leading && <p className="-mt-1.5 mb-2.5 text-muted-foreground">Compared against second place</p>}
      {data ? (
        <>
          <Comparison comparison={data} from={from} />
          <Button asChild variant="secondary" className="mt-4 hover:bg-border">
            <Link href={squadHref(id, data.rival_manager_id, gw)}>Compare both squads</Link>
          </Button>
        </>
      ) : error ? (
        <Failure error={error} onRetry={refetch} busy={isFetching} />
      ) : (
        <ComparisonSkeleton />
      )}
    </Section>
  );
}

interface ComparisonProps {
  comparison: DifferentialsResponse;
  from: Origin;
}

function Comparison({ comparison: { rival, me, rows }, from }: ComparisonProps) {
  return (
    <>
      <dl className="mb-[18px]">
        <Entry {...rival} />
        <Entry {...me} mine />
      </dl>
      {rows.length === 0 ? (
        <p>You and {rival.entry_name} have the same multipliers everywhere.</p>
      ) : (
        <table className="w-full">
          <caption className="sr-only">Where you differ</caption>
          <thead>
            <tr>
              <ColumnHeader>Where you differ</ColumnHeader>
              <ColumnHeader right>You</ColumnHeader>
              <ColumnHeader right>Rival</ColumnHeader>
              <ColumnHeader right>Delta</ColumnHeader>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ my_multiplier, rival_multiplier, delta, ...player }) => (
              <tr key={player.element_id} className="*:h-[38px] *:border-t *:border-rule *:p-0">
                <th scope="row" className="text-left font-normal">
                  <PlayerLink player={player} from={from} />
                </th>
                <Figure>{multiplier(my_multiplier)}</Figure>
                <Figure>{multiplier(rival_multiplier)}</Figure>
                <Figure className={cn("font-[650]", delta > 0 ? "text-mine" : "text-against")}>
                  {signedInteger(delta)}
                </Figure>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

const Entry = ({ entry_name, rank, total, mine }: EntryRef & { mine?: boolean }) => (
  <div className="flex items-baseline justify-between gap-3 py-[5px]">
    <dt className="min-w-0 break-words text-muted-foreground">
      {entry_name}
      {mine && " (you)"} <span className="block text-small leading-[21px]">rank {integer(rank)}</span>
    </dt>
    <dd className="font-semibold">{integer(total)}</dd>
  </div>
);

const Figure = ({ className, children }: { className?: string; children: ReactNode }) => (
  <td className={cn("narrow w-[52px] text-right", className)}>{children}</td>
);

interface FailureProps {
  error: Error;
  onRetry: () => void;
  busy: boolean;
}

function Failure({ error, onRetry, busy }: FailureProps) {
  const { code, details } = error instanceof ApiError ? error : { code: null, details: null };
  if (code === "no_comparison_target") return <p>You are the only entry in this league.</p>;
  if (code === "comparison_target_missing_picks") {
    return (
      <p>
        Entry {String(details.entry_id)}’s picks were not stored for gameweek {String(details.gameweek)}, so there is
        nothing to compare.
      </p>
    );
  }
  return (
    <>
      <p>The comparison could not be loaded.</p>
      <Button variant="secondary" className="mt-3" onClick={onRetry} disabled={busy}>
        {busy ? "Trying again" : "Try again"}
      </Button>
    </>
  );
}

const ComparisonSkeleton = () => (
  <div aria-busy="true" className="space-y-6 pt-2">
    {["w-40", "w-44", "w-full", "w-full", "w-full"].map((width, i) => (
      <Skeleton key={i} className={width} />
    ))}
  </div>
);
