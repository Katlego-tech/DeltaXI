import { CELL } from "@/components/shared/cell";
import type { LeagueAssetOut } from "@/lib/api";
import type { Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import { RadarRow } from "./radar-row";

interface RadarGroupProps {
  name: string;
  hint: string;
  /** Said when nobody is in the group. */
  empty: string;
  assets: LeagueAssetOut[];
  span: number;
  from: Origin;
}

export function RadarGroup({ name, hint, empty, assets, span, from }: RadarGroupProps) {
  return (
    <tbody role="rowgroup" className="block desk:table-row-group">
      <tr role="row" className="block pt-[18px] pb-0.5 desk:table-row">
        <th
          role="rowheader"
          scope="rowgroup"
          colSpan={5}
          className="block p-0 text-left align-middle font-[650] [font-stretch:106%] desk:table-cell desk:h-11 desk:pt-2.5"
        >
          {name}{" "}
          <span className="block text-[13px] font-normal text-muted-foreground [font-stretch:100%] desk:ml-1 desk:inline">
            {hint}
          </span>
        </th>
      </tr>
      {assets.length > 0 ? (
        assets.map((asset, i) => (
          <RadarRow key={asset.element_id} asset={asset} span={span} from={from} first={i === 0} />
        ))
      ) : (
        <tr role="row" className="block desk:table-row">
          <td role="cell" colSpan={5} className={cn(CELL, "text-muted-foreground desk:h-9 desk:border-t-0")}>
            None. {empty}
          </td>
        </tr>
      )}
    </tbody>
  );
}
