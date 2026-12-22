import { CELL } from "@/components/shared/cell";
import { ExposureBar } from "@/components/shared/exposure-bar";
import { Skeleton } from "@/components/shared/skeleton";
import type { LeagueAssetOut } from "@/lib/api";
import type { Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import { PlayerHeader, ShareCells } from "./player-cells";

const ROW = "grid grid-cols-12 gap-y-2 border-t border-rule py-3 desk:table-row desk:border-0 desk:*:h-9";
const NAME = "col-span-12";
const FIGURE = "col-span-4";
const EXPOSURE = "col-span-12 desk:pl-9";

interface RadarRowProps {
  asset: LeagueAssetOut;
  /** The scale shared by every bar on the page. */
  span: number;
  from: Origin;
  /** The first of its group has the group's heading above it, and no rule. */
  first: boolean;
}

export function RadarRow({ asset, span, from, first }: RadarRowProps) {
  return (
    <tr role="row" className={cn(ROW, first && "border-t-0 desk:*:border-t-0")}>
      <PlayerHeader player={asset} from={from} className={NAME} />
      <ShareCells asset={asset} className={FIGURE} />
      <td role="cell" className={cn(CELL, EXPOSURE)}>
        <span className="sr-only desk:hidden">Net exposure, pp </span>
        <ExposureBar value={asset.net_exposure_pp} span={span} />
      </td>
    </tr>
  );
}

export const RadarRowSkeleton = () => (
  <tr role="row" className={ROW}>
    <td role="cell" className={cn(CELL, NAME)}>
      <Skeleton className="w-24" />
    </td>
    {["w-11", "w-11", "w-14"].map((width, i) => (
      <td key={i} role="cell" className={cn(CELL, FIGURE)}>
        <Skeleton className={cn(width, "desk:ml-auto")} />
      </td>
    ))}
    <td role="cell" className={cn(CELL, EXPOSURE)}>
      <Skeleton />
    </td>
  </tr>
);
