"use client";

import { memo, type ReactNode } from "react";
import { ColumnHeader } from "@/components/shared/cell";
import { gameweeksOf, RUN_COLUMNS } from "@/components/shared/fixture-run";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { SquadFacts } from "@/lib/api";
import { FixtureKey } from "./fixture-key";
import { SquadRow, SquadRowSkeleton } from "./squad-row";

const STARTERS = 11;
const BENCH = 4;
const WIDTHS = [40, 172, 224, 46, 58, 60, 262, 50, 50, 84, 96, 70, 58, 76];

interface SquadTableProps {
  facts?: SquadFacts;
  /** The gameweek of the address, for the way back from a player. */
  gw?: string | null;
}

/**
 * My fifteen in squad order. Without facts it shows its headings and empty rows. A poll for the summary that brings the same
 * facts does not draw it again.
 */
export const SquadTable = memo(function SquadTable({ facts, gw = null }: SquadTableProps) {
  // An object with numeric keys comes back in key order, so the order is taken from the slots.
  const squad = facts && Object.values(facts.players).sort((a, b) => a.squad_slot - b.squad_slot);
  const rows = (from: number, count: number) =>
    facts && squad
      ? squad
          .slice(from, from + count)
          .map(({ element_id }) => (
            <SquadRow key={element_id} facts={facts} elementId={element_id} bench={from === STARTERS} gw={gw} />
          ))
      : Array.from({ length: count }, (_, i) => <SquadRowSkeleton key={i} index={i} />);
  return (
    <div>
      <div className="mb-3 desk:flex desk:items-center desk:justify-between desk:gap-6">
        <h2 id="squad-heading" className="role-section">
          Your squad
        </h2>
        <div className="narrow mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-small text-muted-foreground desk:mt-0 desk:gap-x-6">
          <FixtureKey />
          <div className="desk:hidden">
            <SaleRule>How the sale price is worked out</SaleRule>
          </div>
        </div>
      </div>
      <div
        role="region"
        aria-labelledby="squad-heading"
        tabIndex={0}
        className="relative desk:-mx-(--sheet-pad) desk:overflow-x-auto desk:px-(--sheet-pad) desk:pb-2 desk:focus-visible:-outline-offset-2"
      >
        <table
          role="table"
          aria-busy={!facts}
          className="block w-full desk:table desk:min-w-[1320px] desk:table-fixed"
        >
          <caption className="sr-only">
            {facts ? `Your squad as of the GW${facts.squad_as_of_gameweek} deadline` : "Your squad"}
          </caption>
          <colgroup className="hidden desk:table-column-group">
            {WIDTHS.map((width, i) => (
              <col key={i} style={{ width }} />
            ))}
          </colgroup>
          <thead role="rowgroup" className="hidden desk:table-header-group">
            <tr role="row">
              <ColumnHeader>
                <span className="sr-only">Position</span>
              </ColumnHeader>
              <ColumnHeader>Player</ColumnHeader>
              <ColumnHeader>
                Availability and chance <br />
                of playing next round
              </ColumnHeader>
              <ColumnHeader right>Form</ColumnHeader>
              <ColumnHeader right>
                Exp. pts <br />
                by FPL
              </ColumnHeader>
              <ColumnHeader right>
                Owned <br />
                by
              </ColumnHeader>
              <ColumnHeader className="pl-[22px]">{squad ? <Gameweeks of={gameweeksOf(squad[0]!)} /> : "Next five fixtures"}</ColumnHeader>
              <ColumnHeader right>
                Next 3 <br />
                avg
              </ColumnHeader>
              <ColumnHeader right>
                Next 5 <br />
                avg
              </ColumnHeader>
              <ColumnHeader right>
                Net <br />
                transfers
              </ColumnHeader>
              <ColumnHeader right>
                Bought <br />
                for
              </ColumnHeader>
              <ColumnHeader right>
                Price <br />
                now
              </ColumnHeader>
              <ColumnHeader right>
                This <br />
                GW
              </ColumnHeader>
              <ColumnHeader right>
                <SaleRule>
                  Sells for, <br />
                  by DeltaXI
                </SaleRule>
              </ColumnHeader>
            </tr>
          </thead>
          <Group name="Starting XI">{rows(0, STARTERS)}</Group>
          <Group name="Bench">{rows(STARTERS, BENCH)}</Group>
        </table>
      </div>
    </div>
  );
});

const Gameweeks = ({ of }: { of: number[] }) => (
  <span className={RUN_COLUMNS}>
    {of.map((gameweek) => (
      <span key={gameweek}>GW{gameweek} </span>
    ))}
  </span>
);

/** The two halves of the squad. The heading sits in the group it names. */
function Group({ name, children }: { name: string; children: ReactNode }) {
  return (
    <tbody role="rowgroup" className="block desk:table-row-group">
      <tr role="row" className="block pt-2 pb-1 desk:table-row">
        <th
          role="rowheader"
          scope="rowgroup"
          colSpan={WIDTHS.length}
          className="block px-0 py-[7px] text-left align-middle text-[13px] font-[650] [font-stretch:106%] desk:table-cell desk:h-[34px] desk:py-0"
        >
          {name}
        </th>
      </tr>
      {children}
    </tbody>
  );
}

const SaleRule = ({ children }: { children: ReactNode }) => (
  <Popover>
    <PopoverTrigger className="text-inherit underline decoration-input underline-offset-[3px] hover:decoration-current [text-align:inherit]">
      {children}
    </PopoverTrigger>
    <PopoverContent aria-label="How the sale price is worked out">
      FPL does not publish this price, so DeltaXI works it out by FPL’s rule: you keep half of any rise since you
      bought the player, rounded down to £0.1m, and you take the whole of any fall.
    </PopoverContent>
  </Popover>
);
