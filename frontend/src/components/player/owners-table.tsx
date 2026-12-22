import Link from "next/link";
import { Armband } from "@/components/shared/armband";
import { CELL, Cell, ColumnHeader, ROW_LINK, ROW_NAME } from "@/components/shared/cell";
import type { LeagueOwner } from "@/lib/api";
import { integer, multiplier } from "@/lib/format";
import { squadHref } from "@/lib/href";
import { cn } from "@/lib/utils";

const WIDTHS = [undefined, 80, 65, 41, 96, 71];

/** My own row is filled, 12 px past the table on both sides. */
const ROW = "grid grid-cols-12 gap-y-2 border-t border-rule py-3 desk:table-row desk:border-0";
const MY_ROW =
  "bg-secondary max-desk:-mx-4 max-desk:px-4 desk:[&>:first-child]:shadow-[-12px_0_0_var(--secondary)] desk:[&>:last-child]:shadow-[12px_0_0_var(--secondary)]";
const FIGURE = "col-span-3";

interface OwnersTableProps {
  owners: LeagueOwner[];
  leagueId: string;
  gw: string | null;
}

/** The entries that have the player, in the API's order. Each but mine leads to our comparison. */
export function OwnersTable({ owners, leagueId, gw }: OwnersTableProps) {
  return (
    <table role="table" className="block w-full desk:table desk:max-w-[860px] desk:table-fixed">
      <caption className="sr-only">Owned by</caption>
      <colgroup className="hidden desk:table-column-group">
        {WIDTHS.map((width, i) => (
          <col key={i} style={{ width }} />
        ))}
      </colgroup>
      <thead role="rowgroup" className="hidden desk:table-header-group">
        <tr role="row">
          <ColumnHeader>Owned by</ColumnHeader>
          <ColumnHeader right>Rank</ColumnHeader>
          <ColumnHeader right>Points</ColumnHeader>
          <ColumnHeader right>Slot</ColumnHeader>
          <ColumnHeader right>Multiplier</ColumnHeader>
          <ColumnHeader>
            <span className="sr-only">Armband</span>
          </ColumnHeader>
        </tr>
      </thead>
      <tbody role="rowgroup" className="block desk:table-row-group">
        {owners.map((owner, i) => (
          <tr key={owner.manager_id} role="row" className={cn(ROW, owner.is_me && MY_ROW)}>
            <th role="rowheader" scope="row" className={cn(CELL, "col-span-10 break-words max-desk:-order-2 desk:pr-4")}>
              {owner.is_me ? (
                <span className={ROW_NAME}>{owner.entry_name} (you)</span>
              ) : (
                <Link href={squadHref(leagueId, owner.manager_id, gw)} className={ROW_LINK}>
                  {owner.entry_name}
                </Link>
              )}{" "}
              <span className="ml-1 text-small text-muted-foreground">{owner.player_name}</span>
            </th>
            <Cell label="Rank" className={FIGURE}>
              {integer(owner.rank)}
            </Cell>
            <Cell label="Points" className={FIGURE}>
              {integer(owner.total)}
            </Cell>
            <Cell label="Slot" className={FIGURE}>
              {owner.squad_slot}
            </Cell>
            <Cell label="Multiplier" className={FIGURE}>
              {multiplier(owner.multiplier)}
            </Cell>
            <td role="cell" className={cn(CELL, "col-span-2 max-desk:-order-1 max-desk:text-right desk:pl-3")}>
              <Armband {...owner} at={`/owners/${i}`} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
