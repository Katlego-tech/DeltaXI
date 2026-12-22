import { Armband } from "@/components/shared/armband";
import { FixtureRun } from "@/components/shared/fixture-run";
import { Skeleton } from "@/components/shared/skeleton";
import { PlayerLink } from "@/components/shared/player-link";
import { StatusPill } from "@/components/shared/status-pill";
import type { SquadFacts } from "@/lib/api";
import { percent, signedInteger } from "@/lib/format";
import type { Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import { CELL, Cell } from "@/components/shared/cell";
import { PriceCells } from "./price-cells";

/** `--row` is the row's fill; `--edge` carries it 12 px past the table on both sides. */
const ROW =
  "grid scroll-m-24 grid-cols-12 gap-y-[9px] border-t border-rule bg-(--row) pt-3.5 pb-4 [--edge:var(--card)] [--row:var(--card)] target:[--edge:var(--secondary)] target:[--row:var(--secondary)] [tr:first-child+&]:border-t-0 desk:table-row desk:border-0 desk:[&>:first-child]:shadow-[-12px_0_0_var(--edge)] desk:[&>:last-child]:shadow-[12px_0_0_var(--edge)]";
const BENCH_ROW = "-mx-4 px-4 [--edge:var(--muted)] [--row:var(--muted)] desk:mx-0 desk:px-0";
const FIGURE = "order-4 col-span-3";
const AVERAGE = "order-3 col-span-2";

export const rowId = (elementId: number) => `player-${elementId}`;

/** The fixtures the player's tough run flag cites. No flag, no line, whatever the average is. */
function toughFixtures(facts: SquadFacts, elementId: number) {
  const flag = facts.flags.find(({ kind, element_id }) => kind === "tough_run" && element_id === elementId);
  const cited = flag?.fact_refs.map((ref) => /\/fixtures\/(\d+)\//.exec(ref)?.[1]).filter((index) => index !== undefined);
  return new Set(cited?.map(Number));
}

interface SquadRowProps {
  facts: SquadFacts;
  elementId: number;
  bench: boolean;
  gw: string | null;
}

export function SquadRow({ facts, elementId, bench, gw }: SquadRowProps) {
  const player = facts.players[elementId]!;
  const at = `/squad/players/${elementId}`;
  const tough = toughFixtures(facts, elementId);
  const { position, news } = player;
  const from: Origin = { gw };
  const plain = player.status === "a" && !news;
  return (
    <tr
      role="row"
      id={rowId(elementId)}
      tabIndex={-1}
      data-fact={`${at}/squad_slot`}
      className={cn(ROW, bench && BENCH_ROW)}
    >
      <td role="cell" className={cn(CELL, "hidden text-small text-muted-foreground")}>
        <span data-fact={`${at}/position`}>{position}</span>
      </td>
      <th role="rowheader" scope="row" className={cn(CELL, plain ? "col-span-9" : "col-span-12")}>
        <span className="flex items-center gap-[7px]">
          <span data-fact={`${at}/web_name`} className="whitespace-nowrap">
            <PlayerLink player={player} from={from} />
          </span>{" "}
          <span className="text-small text-muted-foreground">
            <span data-fact={`${at}/team_short_name`}>{player.team_short_name}</span>
            <span data-fact={`${at}/position`} className="desk:hidden">
              {" "}
              {position}
            </span>
          </span>{" "}
          <Armband {...player} at={at} />
        </span>
      </th>
      <td role="cell" className={cn(CELL, "text-small leading-[15px]", plain ? "col-span-3" : "col-span-12 -mt-[5px] desk:mt-0")}>
        <div
          className={cn(
            "flex items-center gap-x-2 gap-y-0.5 has-[[data-cited]]:gap-2.5 desk:flex-col desk:items-start desk:has-[[data-cited]]:py-[7px]",
            plain ? "justify-end leading-[21px] desk:leading-[15px]" : "flex-wrap",
          )}
        >
          <StatusPill {...player} at={at} />
          {news && <span data-fact={`${at}/news`}>{news}</span>}
        </div>
      </td>
      <Cell label="Form" className={FIGURE}>
        <span data-fact={`${at}/form`}>{player.form}</span>
      </Cell>
      <Cell label="FPL exp. pts" className={FIGURE}>
        <Decimal value={player.ep_next} at={`${at}/ep_next`} />
      </Cell>
      <Cell label="Owned by" className={FIGURE}>
        <span data-fact={`${at}/selected_by_percent`}>{percent(player.selected_by_percent)}</span>
      </Cell>
      <td role="cell" className={cn(CELL, "order-3 col-span-8 pr-3.5 pb-[5px] desk:pr-0 desk:pb-0 desk:pl-[22px]")}>
        <span className="block text-small leading-[15px] text-muted-foreground desk:hidden">Next five fixtures</span>
        <FixtureRun player={player} at={at} tough={tough} />
      </td>
      <Cell label="Next 3" className={cn(AVERAGE, tough.size > 0 && "desk:text-against")}>
        <Decimal
          value={player.next3_avg_fdr}
          at={`${at}/next3_avg_fdr`}
          className={tough.size > 0 ? "font-[650] text-against" : undefined}
        />
      </Cell>
      <Cell label="Next 5" className={AVERAGE}>
        <Decimal value={player.next5_avg_fdr} at={`${at}/next5_avg_fdr`} />
      </Cell>
      <Cell label="Net transfers" className={FIGURE}>
        <span data-fact={`${at}/net_transfers_event`}>{signedInteger(player.net_transfers_event)}</span>
      </Cell>
      <PriceCells player={player} holding={facts.holdings[elementId]!} />
    </tr>
  );
}

const Decimal = ({ value, at, className }: { value: string | null; at: string; className?: string }) => (
  <span data-fact={at} className={value === null ? "text-muted-foreground" : className}>
    {value ?? "–"}
  </span>
);

/** The widths of real names, so the loading table looks like a squad and not a grille. */
const NAMES = ["w-[72px]", "w-[98px]", "w-[84px]"];

export function SquadRowSkeleton({ index }: { index: number }) {
  const cells = [NAMES[index % NAMES.length], "w-[62px]", "hidden desk:block w-6", "hidden desk:block w-6", "hidden desk:block w-9"];
  return (
    <tr role="row" className={cn(ROW, "min-h-[150px]")}>
      <td role="cell" className={cn(CELL, "hidden")}>
        <Skeleton className="w-6" />
      </td>
      {cells.map((width, i) => (
        <td key={i} role="cell" className={cn(CELL, "col-span-6")}>
          <Skeleton className={cn(width, i > 0 && "ml-auto", i === 1 && "desk:ml-0")} />
        </td>
      ))}
      <td role="cell" className={cn(CELL, "col-span-12 desk:pl-[22px]")}>
        <Skeleton />
      </td>
      {["w-7", "w-7", "w-11", "w-11", "w-11", "w-6", "w-11"].map((width, i) => (
        <td key={i} role="cell" className={cn(CELL, "col-span-3")}>
          <Skeleton className={cn(width, "desk:ml-auto")} />
        </td>
      ))}
    </tr>
  );
}
