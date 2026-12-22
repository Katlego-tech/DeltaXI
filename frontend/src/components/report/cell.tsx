import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/**
 * A table cell that becomes a labelled block on a phone, where the column headers are gone. The
 * roles are written out because a browser may drop them when `display` changes.
 */
export const CELL = "narrow block p-0 text-left align-middle font-normal desk:table-cell desk:h-12 desk:border-t desk:border-rule";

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
