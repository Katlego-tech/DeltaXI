"use client";

import { memo, type ReactNode } from "react";
import { gameweeksOf, RUN_COLUMNS } from "@/components/shared/fixture-run";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { SquadFacts } from "@/lib/api";
import { cn } from "@/lib/utils";
import { FixtureKey } from "./fixture-key";
import { SquadRow, SquadRowSkeleton } from "./squad-row";

const STARTERS = 11;
const BENCH = 4;
const WIDTHS = [40, 172, 224, 46, 58, 60, 262, 50, 50, 84, 96, 70, 58, 76];

/**
 * My fifteen in squad order. Without facts it shows its headings and empty rows. A poll for the summary that brings the same
 * facts does not draw it again.
 */
export const SquadTable = memo(function SquadTable({ facts }: { facts?: SquadFacts }) {
  // An object with numeric keys comes back in key order, so the order is taken from the slots.
  const squad = facts && Object.values(facts.players).sort((a, b) => a.squad_slot - b.squad_slot);
  const rows = (from: number, count: number) =>
    facts && squad
      ? squad
          .slice(from, from + count)
          .map(({ element_id }) => (
            <SquadRow key={element_id} facts={facts} elementId={element_id} bench={from === STARTERS} />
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
              <Header>
                <span className="sr-only">Position</span>
              </Header>
              <Header>Player</Header>
              <Header>
                Availability and chance <br />
                of playing next round
              </Header>
              <Header right>Form</Header>
              <Header right>
                Exp. pts <br />
                by FPL
              </Header>
              <Header right>
                Owned <br />
                by
              </Header>
              <Header className="pl-[22px]">{squad ? <Gameweeks of={gameweeksOf(squad[0]!)} /> : "Next five fixtures"}</Header>
              <Header right>
                Next 3 <br />
                avg
              </Header>
              <Header right>
                Next 5 <br />
                avg
              </Header>
              <Header right>
                Net <br />
                transfers
              </Header>
              <Header right>
                Bought <br />
                for
              </Header>
              <Header right>
                Price <br />
                now
              </Header>
              <Header right>
                This <br />
                GW
              </Header>
              <Header right>
                <SaleRule>
                  Sells for, <br />
                  by DeltaXI
                </SaleRule>
              </Header>
            </tr>
          </thead>
          <Group name="Starting XI">{rows(0, STARTERS)}</Group>
          <Group name="Bench">{rows(STARTERS, BENCH)}</Group>
        </table>
      </div>
    </div>
  );
});

function Header({ right, className, children }: { right?: boolean; className?: string; children: ReactNode }) {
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
