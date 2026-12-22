import Link from "next/link";
import type { ReactNode } from "react";
import { CELL, Cell, ColumnHeader, ROW_NAME, TEXT_LINK } from "@/components/shared/cell";
import { Skeleton } from "@/components/shared/skeleton";
import type { LeagueItem, LeagueRun, LeaguesResponse } from "@/lib/api";
import { integer } from "@/lib/format";
import { leagueHref } from "@/lib/href";
import { cn } from "@/lib/utils";

const ROW =
  "grid grid-cols-12 gap-y-2 border-t border-rule py-3 desk:table-row desk:border-0 desk:*:h-[60px]";
const FIGURE = "col-span-4";
const ANALYSIS = "col-span-12 desk:py-2 desk:pl-12 desk:text-left";

/** Every league in the API's order. Without a response it shows its headings and empty rows. */
export function LeagueTable({ response }: { response?: LeaguesResponse }) {
  return (
    <table
      role="table"
      aria-busy={!response}
      className="mt-5 block w-full desk:mt-7 desk:table desk:max-w-[1080px] desk:table-fixed"
    >
      <caption className="sr-only">Your leagues</caption>
      <colgroup className="hidden desk:table-column-group">
        {["25%", "8.5%", "7.5%", "9%", "50%"].map((width, i) => (
          <col key={i} style={{ width }} />
        ))}
      </colgroup>
      <thead role="rowgroup" className="hidden desk:table-header-group">
        <tr role="row">
          <ColumnHeader>League</ColumnHeader>
          <ColumnHeader right>Entries</ColumnHeader>
          <ColumnHeader right>Your rank</ColumnHeader>
          <ColumnHeader right>Your points</ColumnHeader>
          <ColumnHeader className="pl-12">Analysis</ColumnHeader>
        </tr>
      </thead>
      <tbody role="rowgroup" className="block desk:table-row-group">
        {response ? <Leagues {...response} /> : [0, 1, 2].map((i) => <RowSkeleton key={i} />)}
      </tbody>
    </table>
  );
}

function Leagues({ leagues, gameweek, stale }: LeaguesResponse) {
  if (leagues.length === 0) {
    return (
      <tr role="row" className={ROW}>
        <td role="cell" colSpan={5} className={cn(CELL, "col-span-12 text-muted-foreground")}>
          You are not in any league.
        </td>
      </tr>
    );
  }
  // Last good data can be of an earlier gameweek than the one a league opens on by itself.
  const gw = stale && String(gameweek);
  return leagues.map((league) => (
    <tr key={league.league_id} role="row" className={ROW}>
      <th role="rowheader" scope="row" className={cn(CELL, "col-span-12")}>
        {league.analysed ? (
          <Link
            href={leagueHref(String(league.league_id), { gw })}
            className={cn(ROW_NAME, TEXT_LINK, "max-desk:block max-desk:py-1.5")}
          >
            {league.name}
          </Link>
        ) : (
          <span className={ROW_NAME}>{league.name}</span>
        )}
      </th>
      <Figure label="Entries" value={league.size} />
      <Figure label="Your rank" value={league.my_rank} />
      <Figure label="Your points" value={league.my_total} />
      <Cell label="Analysis" className={ANALYSIS}>
        <Analysis league={league} gameweek={gameweek} />
      </Cell>
    </tr>
  ));
}

const Figure = ({ label, value }: { label: string; value: number | null }) => (
  <Cell label={label} className={FIGURE}>
    <span className={value === null ? "text-muted-foreground" : undefined}>{integer(value)}</span>
  </Cell>
);

function Analysis({ league, gameweek }: { league: LeagueItem; gameweek: number }) {
  const { metrics_status, skip_reason, last_run } = league;
  const failed = last_run?.status === "failed" && last_run;
  if (metrics_status) {
    return (
      <span className="flex flex-wrap items-center gap-x-2">
        <Pill status={metrics_status} />
        <Quiet>
          {league.n_entries} of {league.expected_entries} entries, GW{league.ingested_gameweek}
        </Quiet>
        {failed && <Failed run={failed} />}
      </span>
    );
  }
  if (skip_reason) return <Quiet>{skip_reason}</Quiet>;
  return failed ? <Failed run={failed} /> : <Quiet>Not analysed for GW{gameweek} yet</Quiet>;
}

/** The newest run may be of another gameweek than the list, so it is named. */
const Failed = ({ run: { gameweek, error } }: { run: LeagueRun }) => (
  <span className="min-w-0">
    <span className="text-notice">The {gameweek === null ? "last" : `GW${gameweek}`} analysis failed</span>
    {error && <Quiet className="block wrap-anywhere">{error}</Quiet>}
  </span>
);

const Quiet = ({ className, children }: { className?: string; children: ReactNode }) => (
  <span className={cn("text-muted-foreground", className)}>{children}</span>
);

const Pill = ({ status }: { status: "complete" | "partial" }) => (
  <span
    className={cn(
      "inline-flex h-5 items-center rounded-chip px-[7px] text-small leading-none font-semibold",
      status === "complete" ? "bg-mine-soft text-mine" : "bg-notice-soft text-notice",
    )}
  >
    {status === "complete" ? "Complete" : "Partial"}
  </span>
);

const RowSkeleton = () => (
  <tr role="row" className={ROW}>
    <td role="cell" className={cn(CELL, "col-span-12")}>
      <Skeleton className="w-36" />
    </td>
    {["w-6", "w-6", "w-8"].map((width, i) => (
      <td key={i} role="cell" className={cn(CELL, FIGURE)}>
        <Skeleton className={cn(width, "desk:ml-auto")} />
      </td>
    ))}
    <td role="cell" className={cn(CELL, ANALYSIS)}>
      <Skeleton className="w-44" />
    </td>
  </tr>
);
