import { Skeleton } from "@/components/shared/skeleton";
import type { LeagueRef, StrategyListItem as Item } from "@/lib/api";
import { cn } from "@/lib/utils";
import { ITEM, StrategyListItem } from "./strategy-list-item";

/** Every strategy in the API's order. */
export const StrategyList = ({ strategies, leagues }: { strategies: Item[]; leagues: LeagueRef[] }) => (
  <ul aria-label="Strategies">
    {strategies.map((item) => (
      <StrategyListItem key={`${item.strategy_id} ${item.league_id}`} item={item} leagues={leagues} />
    ))}
  </ul>
);

export const StrategyListSkeleton = () => (
  <div aria-busy="true">
    {Array.from({ length: 6 }, (_, i) => (
      <div key={i} data-placeholder="" className={cn(ITEM, "min-h-[89px]")}>
        <div className="space-y-3 pt-1">
          <Skeleton className="w-32" />
          <Skeleton className="w-20" />
        </div>
        <div className="space-y-[9px] pt-1 max-desk:col-span-2">
          <Skeleton className="w-[82%]" />
          <Skeleton className="w-2/5" />
        </div>
      </div>
    ))}
  </div>
);
