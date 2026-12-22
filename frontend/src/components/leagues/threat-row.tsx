import { CELL, Cell } from "@/components/shared/cell";
import { Skeleton } from "@/components/shared/skeleton";
import type { LeagueAssetOut } from "@/lib/api";
import { netExposure } from "@/lib/format";
import type { Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import { ExposureGap } from "./exposure-gap";
import { PlayerHeader, ShareCells } from "./player-cells";

const ROW =
  "grid grid-cols-12 items-end gap-y-2 border-t border-rule py-3 desk:table-row desk:border-0 desk:*:h-14";
const NAME = "-order-2 col-span-8";
const NET = "-order-1 col-span-4 text-right";
const FIGURE = "col-span-3";
const OWNERS = "col-span-4 desk:text-left";
const GAP = "col-span-12 px-[7px] desk:px-0 desk:pl-12";

interface ThreatRowProps {
  asset: LeagueAssetOut;
  entries: number;
  scale: number;
  from: Origin;
}

export function ThreatRow({ asset, entries, scale, from }: ThreatRowProps) {
  return (
    <tr role="row" className={ROW}>
      <PlayerHeader player={asset} from={from} className={NAME} />
      <Cell label="In the squad of" className={OWNERS}>
        {asset.owners_count} of {entries} entries
      </Cell>
      <ShareCells asset={asset} className={FIGURE} last="col-span-2 whitespace-nowrap" />
      <td role="cell" className={cn(CELL, GAP)}>
        <ExposureGap asset={asset} scale={scale} />
      </td>
      <Cell label="Net exposure" className={NET}>
        <span className="text-lead leading-[21px] font-[650] text-against">{netExposure(asset.net_exposure_pp)}</span>
      </Cell>
    </tr>
  );
}

export const ThreatRowSkeleton = () => (
  <tr role="row" className={ROW}>
    <td role="cell" className={cn(CELL, NAME)}>
      <Skeleton className="w-24" />
    </td>
    {[cn(OWNERS, "*:w-[70px]"), cn(FIGURE, "*:w-11 desk:*:ml-auto"), cn(FIGURE, "*:w-11 desk:*:ml-auto"), "col-span-2 desk:*:ml-auto desk:*:w-14", GAP, cn(NET, "*:ml-auto *:w-12")].map(
      (className, i) => (
        <td key={i} role="cell" className={cn(CELL, className)}>
          <Skeleton />
        </td>
      ),
    )}
  </tr>
);
