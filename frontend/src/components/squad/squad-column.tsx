import { useId, type ReactNode } from "react";
import { Skeleton } from "@/components/shared/skeleton";
import type { ComparedEntry, ComparedPick } from "@/lib/api";
import { integer } from "@/lib/format";
import type { Origin } from "@/lib/href";
import { FIRST_BENCH_SLOT } from "@/lib/squad";
import { cn } from "@/lib/utils";
import { CHIPS } from "@/lib/words";
import { PickRow, PickRowSkeleton } from "./pick-row";

const STARTERS = 11;
const BENCH = 4;
/** Fifteen players and the two group headings. `SharedLinks` counts on all of them being equally high. */
export const ROWS = STARTERS + BENCH + 2;

/** Both columns share the page's two rows, so the squads start and end at the same height. */
const COLUMN = "row-span-2 grid min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-subgrid";
const TABLE = "grid grid-cols-[minmax(0,1fr)] grid-rows-[repeat(17,minmax(44px,1fr))] desk:grid-rows-[repeat(17,minmax(38px,1fr))]";

export interface Side {
  /** Mine is on the left and reads left to right; the rival's mirrors it. */
  side: "mine" | "theirs";
}

interface SquadColumnProps extends Side {
  entry: ComparedEntry;
  picks: ComparedPick[];
  /** The other squad's multiplier of a player, for the shared ones. */
  others: ReadonlyMap<number, number>;
  from: Origin;
}

export function SquadColumn({ side, entry, picks, others, from }: SquadColumnProps) {
  const id = useId();
  const rows = (group: ComparedPick[]) =>
    group.map((pick) => (
      <PickRow key={pick.element_id} pick={pick} side={side} other={others.get(pick.element_id)} from={from} />
    ));
  const { entry_name, player_name, rank, total, active_chip } = entry;
  return (
    <section aria-labelledby={id} className={cn(COLUMN, side === "theirs" && "text-right")}>
      <header className="pb-4">
        <h2 id={id} className="role-section text-lead leading-[22px] break-words">
          {entry_name}
          {side === "mine" && " (you)"}
        </h2>
        <p className="break-words text-muted-foreground">
          {`${player_name}, rank ${integer(rank)}, ${integer(total)} points. ${
            active_chip ? `${CHIPS[active_chip]} played` : "No chip played"
          }`}
        </p>
      </header>
      <table role="table" aria-labelledby={id} className={TABLE}>
        <Group name="Starting XI" side={side} className="row-span-12">
          {rows(picks.filter(({ squad_slot }) => squad_slot < FIRST_BENCH_SLOT))}
        </Group>
        <Group name="Bench" side={side} className="row-span-5">
          {rows(picks.filter(({ squad_slot }) => squad_slot >= FIRST_BENCH_SLOT))}
        </Group>
      </table>
    </section>
  );
}

export function SquadColumnSkeleton({ side }: Side) {
  const rows = (count: number) => Array.from({ length: count }, (_, i) => <PickRowSkeleton key={i} side={side} />);
  return (
    <div className={COLUMN}>
      <div className={cn("pt-1 pb-3.5", side === "theirs" && "*:ml-auto")}>
        <Skeleton className="h-[18px] w-40 max-w-full" />
        <Skeleton className="mt-2.5 w-72 max-w-full" />
      </div>
      <table
        role="table"
        aria-busy="true"
        aria-label={side === "mine" ? "Your squad" : "The rival’s squad"}
        className={TABLE}
      >
        <Group name="Starting XI" side={side} className="row-span-12">
          {rows(STARTERS)}
        </Group>
        <Group name="Bench" side={side} className="row-span-5">
          {rows(BENCH)}
        </Group>
      </table>
    </div>
  );
}

/** Half a squad under its heading, which sits in the group it names. */
const Group = ({ name, side, className, children }: Side & { name: string; className: string; children: ReactNode }) => (
  <tbody role="rowgroup" className={cn("grid grid-cols-[minmax(0,1fr)] grid-rows-subgrid", className)}>
    <tr role="row" className="flex items-end border-rule [tbody+tbody>&]:border-t">
      <th
        role="rowheader"
        scope="rowgroup"
        className={cn("w-full p-0 pb-[7px] font-[650]", side === "mine" ? "text-left" : "text-right")}
      >
        {name}
      </th>
    </tr>
    {children}
  </tbody>
);
