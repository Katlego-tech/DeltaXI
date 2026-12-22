import { Armband } from "@/components/shared/armband";
import { PlayerLink } from "@/components/shared/player-link";
import { Skeleton } from "@/components/shared/skeleton";
import type { ComparedPick } from "@/lib/api";
import { multiplier } from "@/lib/format";
import type { Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import type { Side } from "./squad-column";

const ROW = "flex items-center gap-x-2.5 border-t border-rule max-desk:py-1";
const toward = (side: Side["side"]) => side === "theirs" && "flex-row-reverse";

interface PickRowProps extends Side {
  pick: ComparedPick;
  /** The same player's multiplier in the other squad; undefined when only this side has them. */
  other: number | undefined;
  from: Origin;
}

/** One player of one squad. Read aloud, the row says what the line to the other squad shows. */
export function PickRow({ pick, side, other, from }: PickRowProps) {
  const own = multiplier(pick.multiplier);
  const both = pick.shared && other !== undefined && [pick.multiplier, other].map(multiplier);
  const [yours, theirs] = both && side === "theirs" ? [...both].reverse() : both || [];
  return (
    <tr role="row" className={cn(ROW, toward(side))}>
      <th
        role="rowheader"
        scope="row"
        className={cn("flex min-w-0 flex-1 flex-wrap items-center gap-x-2.5 p-0 text-left font-normal max-desk:gap-x-1.5", toward(side))}
      >
        <PlayerLink player={pick} from={from} className="min-w-0 break-words" />{" "}
        <span className="narrow text-small whitespace-nowrap text-muted-foreground">
          {pick.team_short_name} {pick.position}
        </span>{" "}
        <Armband {...pick} at={`/${side === "mine" ? "my" : "rival"}_picks/${pick.squad_slot - 1}`} />{" "}
        {!pick.shared && <OnlyTag side={side} />}
      </th>
      <td role="cell" className={cn("narrow shrink-0 p-0 font-semibold", pick.multiplier === 0 && "font-normal text-muted-foreground")}>
        <span aria-hidden={both ? true : undefined}>{own}</span>
        {both && (
          <span className="sr-only">
            in both squads, you {yours}, them {theirs}
          </span>
        )}
      </td>
    </tr>
  );
}

const OnlyTag = ({ side }: Side) => (
  <span
    className={cn(
      "narrow inline-flex h-5 shrink-0 items-center rounded-chip px-[7px] text-small leading-none font-semibold whitespace-nowrap max-desk:px-1 max-desk:text-[11px]",
      side === "mine" ? "bg-mine-soft text-mine" : "bg-against-soft text-against-ink",
    )}
  >
    {side === "mine" ? "Only you" : "Only them"}
  </span>
);

export const PickRowSkeleton = ({ side }: Side) => (
  <tr role="row" className={cn(ROW, toward(side))}>
    <td role="cell" className={cn("flex flex-1 items-center justify-between p-0", toward(side))}>
      <Skeleton className="w-24" />
      <Skeleton className="w-5" />
    </td>
  </tr>
);
