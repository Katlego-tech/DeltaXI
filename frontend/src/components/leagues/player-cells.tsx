import { CELL, Cell } from "@/components/shared/cell";
import { PlayerLink } from "@/components/shared/player-link";
import type { LeagueAssetOut } from "@/lib/api";
import { multiplier, percent } from "@/lib/format";
import type { Origin } from "@/lib/href";
import { FIRST_BENCH_SLOT } from "@/lib/squad";
import { cn } from "@/lib/utils";

interface PlayerHeaderProps {
  player: LeagueAssetOut;
  from: Origin;
  className: string;
}

export function PlayerHeader({ player, from, className }: PlayerHeaderProps) {
  return (
    <th role="rowheader" scope="row" className={cn(CELL, className)}>
      <span className="flex items-baseline gap-[7px]">
        <PlayerLink player={player} from={from} />{" "}
        <span className="text-small whitespace-nowrap text-muted-foreground">
          {player.team_short_name} {player.position}
        </span>
      </span>
    </th>
  );
}

/** How much of the league has the player, and what he is to me. */
export function ShareCells({ asset, className, last = className }: { asset: LeagueAssetOut; className: string; last?: string }) {
  return (
    <>
      <Cell label="ML-Own" className={className}>
        {percent(asset.ml_own_pct)}
      </Cell>
      <Cell label="ML-EO" className={className}>
        {percent(asset.ml_eo_pct)}
      </Cell>
      <Cell label="You" className={last}>
        <MyPlace {...asset} />
      </Cell>
    </>
  );
}

/** A bench player with a multiplier (Bench Boost) counts, so the multiplier is shown. */
function MyPlace({ in_my_squad, my_multiplier, my_squad_slot }: LeagueAssetOut) {
  if (!in_my_squad) return <span className="text-muted-foreground">Not owned</span>;
  if (my_multiplier === 0 && my_squad_slot !== null && my_squad_slot >= FIRST_BENCH_SLOT) {
    return <span className="text-muted-foreground">Bench</span>;
  }
  return <span>{multiplier(my_multiplier)}</span>;
}
