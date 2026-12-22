import { CELL, ColumnHeader } from "@/components/shared/cell";
import { Skeleton } from "@/components/shared/skeleton";
import type { LeagueOverviewResponse } from "@/lib/api";
import type { Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import { GapKey, GapScale, gapScale } from "./exposure-gap";
import { ThreatRow, ThreatRowSkeleton } from "./threat-row";

const WIDTHS = [230, 150, 100, 100, 140, undefined, 130];

/** Who gains the league more than me, in the API's order: worst first. */
export function ThreatTable({ overview, from }: { overview?: LeagueOverviewResponse; from: Origin }) {
  const threats = overview?.rank_threat;
  const scale = gapScale(threats ?? []);
  return (
    <>
      {!threats && <Skeleton className="mt-1.5 mb-[26px] w-full max-w-lg" />}
      {threats && threats.length > 0 && (
        <p className="mb-[22px] max-w-[72ch] text-lead">
          {threats.length === 1
            ? "1 player helps the league more than they help you."
            : `${threats.length} players help the league more than they help you, worst first.`}
        </p>
      )}
      <div
        role="region"
        aria-label="Threat table"
        tabIndex={0}
        className="relative desk:-mx-(--sheet-pad) desk:overflow-x-auto desk:px-(--sheet-pad) desk:pb-2 desk:focus-visible:-outline-offset-2"
      >
        <table
          role="table"
          aria-busy={!threats}
          className="block w-full desk:table desk:min-w-[1200px] desk:table-fixed"
        >
          <caption className="sr-only">Threat table</caption>
          <colgroup className="hidden desk:table-column-group">
            {WIDTHS.map((width, i) => (
              <col key={i} style={{ width }} />
            ))}
          </colgroup>
          <thead role="rowgroup" className="hidden desk:table-header-group">
            <tr role="row">
              <ColumnHeader>Player</ColumnHeader>
              <ColumnHeader>In the squad of</ColumnHeader>
              <ColumnHeader right>ML-Own</ColumnHeader>
              <ColumnHeader right>ML-EO</ColumnHeader>
              <ColumnHeader right>You</ColumnHeader>
              <ColumnHeader className="pl-12">
                <GapScale scale={scale} />
              </ColumnHeader>
              <ColumnHeader right>Net exposure</ColumnHeader>
            </tr>
          </thead>
          <tbody role="rowgroup" className="block desk:table-row-group">
            {!threats && Array.from({ length: 8 }, (_, i) => <ThreatRowSkeleton key={i} />)}
            {threats?.map((asset) => (
              <ThreatRow
                key={asset.element_id}
                asset={asset}
                entries={overview!.n_entries}
                scale={scale}
                from={from}
              />
            ))}
            {threats?.length === 0 && (
              <tr role="row" className="block border-t border-rule py-3 desk:table-row desk:border-0">
                <td role="cell" colSpan={WIDTHS.length} className={cn(CELL, "text-muted-foreground desk:h-14")}>
                  No player in this league gains your rivals more than you.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {threats && threats.length > 0 && <GapKey scale={scale} />}
    </>
  );
}
