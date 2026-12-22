import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/**
 * A table cell that becomes a labelled block on a phone, where the column headers are gone. The
 * roles are written out because a browser may drop them when `display` changes.
 */
export const CELL = "narrow block p-0 text-left align-middle font-normal desk:table-cell desk:h-12 desk:border-t desk:border-rule";

/** The name a row is about: wider than the figures beside it. */
export const ROW_NAME = "text-reading leading-[21px] font-[650] [font-stretch:96%]";

interface CellProps {
  /** The column's name on a phone. */
  label: string;
  className: string;
  children: ReactNode;
}

export function Cell({ label, className, children }: CellProps) {
  return (
    <td role="cell" className={cn(CELL, "desk:text-right", className)}>
      <span className="block text-small leading-[15px] text-muted-foreground desk:hidden">{label}</span>
      {children}
    </td>
  );
}

export function ColumnHeader({ right, className, children }: { right?: boolean; className?: string; children: ReactNode }) {
  return (
    <th
      role="columnheader"
      scope="col"
      className={cn(
        "narrow p-0 pb-2 text-left align-bottom text-small font-medium text-muted-foreground",
        right && "text-right",
        className,
      )}
    >
      {children}
    </th>
  );
}
