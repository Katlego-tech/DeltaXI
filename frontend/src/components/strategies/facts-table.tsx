import type { CSSProperties, ReactNode } from "react";
import { CELL, ColumnHeader } from "@/components/shared/cell";
import { PlayerLink } from "@/components/shared/player-link";
import type { PlayerLabel } from "@/lib/api";
import type { Origin } from "@/lib/href";
import { FIRST_BENCH_SLOT } from "@/lib/squad";
import { cn } from "@/lib/utils";

/** A row that becomes a block of labelled values on a phone. */
export const ROW =
  "grid grid-cols-12 items-end gap-y-2 border-t border-rule py-3 desk:table-row desk:border-0";

/**
 * A cell that stays while the rest of its row scrolls sideways under it. `--row` is the row's fill.
 * The first one also covers the frame's padding beside it.
 */
export const PINNED =
  "desk:sticky desk:z-1 desk:bg-(--row) desk:first:left-0 desk:first:shadow-[-12px_0_0_var(--row),calc(-1*var(--sheet-pad))_0_0_var(--card)]!";

export interface Column {
  name: ReactNode;
  /** In px. A column without one takes what is left. */
  width?: number;
  right?: boolean;
  className?: string;
}

interface FactsTableProps {
  name: string;
  columns: Column[];
  /** In px. A table that needs more than there is scrolls in its own frame. */
  minWidth?: number;
  children: ReactNode;
}

export function FactsTable({ name, columns, minWidth = 0, children }: FactsTableProps) {
  const table = (
    <table
      role="table"
      className="block w-full [--row:var(--card)] desk:table desk:border-separate desk:border-spacing-0 desk:min-w-(--min) desk:table-fixed"
      style={{ "--min": `${minWidth}px` } as CSSProperties}
    >
      <caption className="sr-only">{name}</caption>
      <colgroup className="hidden desk:table-column-group">
        {columns.map(({ width }, i) => (
          <col key={i} style={{ width }} />
        ))}
      </colgroup>
      <thead role="rowgroup" className="hidden desk:table-header-group">
        <tr role="row">
          {columns.map(({ name: header, right, className }, i) => (
            <ColumnHeader key={i} right={right} className={className}>
              {header}
            </ColumnHeader>
          ))}
        </tr>
      </thead>
      <tbody role="rowgroup" className="block desk:table-row-group">
        {children}
      </tbody>
    </table>
  );
  if (!minWidth) return table;
  // Not a landmark: the section around it has the name already.
  return (
    <div
      role="group"
      aria-label={`${name}, table`}
      tabIndex={0}
      className="relative desk:-mx-(--sheet-pad) desk:overflow-x-auto desk:px-(--sheet-pad) desk:pb-2 desk:focus-visible:-outline-offset-2"
    >
      {table}
    </div>
  );
}

type NamedPlayer = Pick<PlayerLabel, "web_name"> & Partial<PlayerLabel> & { element_id: number };

interface PlayerNameProps {
  player: NamedPlayer;
  /** The pointer of the player. */
  at: string;
  /** Another pointer to the same name. */
  alsoAt?: string;
  from: Origin;
  /** Armband, bench and availability, when there is something to say. */
  children?: ReactNode;
}

/** A player's name, team and position, with whatever sets them apart. */
export const PlayerName = ({ player, at, alsoAt = "", from, children }: PlayerNameProps) => (
  <span className="flex flex-wrap items-center gap-x-[7px] gap-y-1">
    <span data-fact={`${at}/web_name ${alsoAt}`.trim()} className="whitespace-nowrap">
      <PlayerLink player={player} from={from} />
    </span>{" "}
    {player.team_short_name && (
      <span className="text-small whitespace-nowrap text-muted-foreground">
        <span data-fact={`${at}/team_short_name`}>{player.team_short_name}</span>
        {player.position && (
          <>
            {" "}
            <span data-fact={`${at}/position`}>{player.position}</span>
          </>
        )}
      </span>
    )}{" "}
    {children}
  </span>
);

/** The cell a player's row is about. */
export const PlayerCell = ({ className, ...props }: PlayerNameProps & { className: string }) => (
  <th role="rowheader" scope="row" className={cn(CELL, className)}>
    <PlayerName {...props} />
  </th>
);

/** A bench player counts in some strategies, so the place is said. */
export const BenchTag = ({ slot, at }: { slot: number | null; at: string }) =>
  slot !== null && slot >= FIRST_BENCH_SLOT ? (
    <>
      <span data-fact={at} className="text-small text-muted-foreground">
        Bench
      </span>{" "}
    </>
  ) : null;

/** One fact as it is shown; a dash when it does not exist. */
export const Fact = ({ at, className, children }: { at: string; className?: string; children: ReactNode }) => (
  <span data-fact={at} className={children === null ? "font-normal text-muted-foreground" : className}>
    {children ?? "–"}
  </span>
);

/** What stands in a block's place when there is nothing in it. */
export const Empty = ({ children }: { children: ReactNode }) => (
  <p className="max-w-[660px] rounded-control border border-dashed border-input px-4 py-3.5">{children}</p>
);
