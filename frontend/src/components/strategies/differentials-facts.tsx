import type { ReactNode } from "react";
import { CELL, Cell } from "@/components/shared/cell";
import { FixtureRun, gameweeksOf, RunHeader } from "@/components/shared/fixture-run";
import { Section } from "@/components/shared/section";
import { StatusPill } from "@/components/shared/status-pill";
import type { DifferentialFlag, DifferentialPlayer, DifferentialsFacts as Facts } from "@/lib/api";
import { percent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { BenchTag, type Column, Empty, Fact, FactsTable, PlayerCell, ROW } from "./facts-table";
import type { FactsProps } from "./strategy-facts";

/** The gameweeks whose average a tough run is judged by. */
const TOUGH_WINDOW = 3;

const FLAGS: Record<DifferentialFlag, [words: string, colours: string]> = {
  not_expected_to_play: ["Not expected to play", "bg-against text-destructive-foreground"],
  tough_run: ["Tough run", "bg-against-soft text-against-ink"],
};

export function DifferentialsFacts(props: FactsProps<Facts>) {
  const { facts, squad, at } = props;
  const { threshold, count, players, next_window_gameweeks } = facts;
  if (players.length === 0) return (
      <Empty>
        You own <Fact at={`${at}/count`}>no differentials</Fact> at{" "}
        <Fact at={`${at}/threshold`}>{percent(threshold)}</Fact> or less.
      </Empty>
    );
  const name = `Your ${count} ${count === 1 ? "differential" : "differentials"}`;
  const first = squad.players[players[0]!.element_id];
  const next = (
    <>
      Next <Fact at={`${at}/next_window_gameweeks`}>{next_window_gameweeks}</Fact>
    </>
  );
  const columns: Column[] = [
    { name: "Player", width: 200 },
    { name: "Owned by", width: 64, right: true },
    { name: "Form", width: 48, right: true },
    { name: "Exp. pts by FPL", width: 66, right: true },
    { name: first ? <RunHeader of={first} /> : "Fixtures", width: 280, className: "pl-[22px]" },
    { name: "Next 3 avg", width: 58, right: true },
    { name: <>{next} avg</>, width: 58, right: true },
    { name: "Flags", width: 150, className: "pl-[22px]" },
  ];
  return (
    <Section
      title={
        <>
          Your <Fact at={`${at}/count`}>{count}</Fact> {count === 1 ? "differential" : "differentials"}
        </>
      }
    >
      <p className="mb-4 text-muted-foreground">
        A differential is owned by at most <Fact at={`${at}/threshold`}>{percent(threshold)}</Fact> of all managers.
      </p>
      <FactsTable name={name} columns={columns} minWidth={924}>
        {players.map((player, i) => (
          <DifferentialRow key={player.element_id} {...props} player={player} at={`${at}/players/${i}`} next={next} />
        ))}
      </FactsTable>
    </Section>
  );
}

function DifferentialRow({ player, squad, at, from, next }: FactsProps<Facts> & { player: DifferentialPlayer; next: ReactNode }) {
  const { status, flags, fixtures } = player;
  // The squad's facts say which gameweeks the run covers, a blank one included.
  const fixture_counts = squad.players[player.element_id]?.fixture_counts ?? {};
  const isTough = flags.includes("tough_run");
  const judged = isTough ? gameweeksOf({ fixture_counts }).slice(0, TOUGH_WINDOW) : [];
  const tough = new Set(fixtures.flatMap(({ gameweek }, i) => (judged.includes(gameweek) ? [i] : [])));
  return (
    <tr role="row" className={ROW}>
      <PlayerCell player={player} at={at} from={from} className="col-span-12">
        <BenchTag slot={player.squad_slot} at={`${at}/squad_slot`} />
        {status !== "a" && <StatusPill status={status} chance_of_playing_next_round={null} at={at} />}
      </PlayerCell>
      <Cell label="Owned by" className="col-span-4">
        <Fact at={`${at}/selected_by_percent`}>{percent(player.selected_by_percent)}</Fact>
      </Cell>
      <Cell label="Form" className="col-span-4">
        <Fact at={`${at}/form`}>{player.form}</Fact>
      </Cell>
      <Cell label="FPL exp. pts" className="col-span-4">
        <Fact at={`${at}/ep_next`}>{player.ep_next}</Fact>
      </Cell>
      <td role="cell" className={cn(CELL, "col-span-12 pb-[5px] desk:pb-0 desk:pl-[22px]")}>
        <FixtureRun player={{ fixtures, fixture_counts }} at={at} tough={tough} />
      </td>
      <Cell label="Next 3" className="col-span-3">
        <Fact at={`${at}/next3_avg_fdr`} className={isTough ? "font-[650] text-against" : undefined}>
          {player.next3_avg_fdr}
        </Fact>
      </Cell>
      <Cell label={next} className="col-span-3">
        <Fact at={`${at}/next5_avg_fdr`}>{player.next5_avg_fdr}</Fact>
      </Cell>
      <Cell label="Flags" className="col-span-6 desk:pl-[22px] desk:text-left">
        <span data-fact={`${at}/flags`} className="inline-flex flex-wrap gap-1">
          {flags.length === 0 && <span className="text-muted-foreground">None</span>}
          {flags.map((flag) => {
            const [words, colours] = FLAGS[flag];
            return (
              <span
                key={flag}
                className={cn(
                  "inline-flex h-5 items-center rounded-chip px-[7px] text-small leading-none font-semibold whitespace-nowrap",
                  colours,
                )}
              >
                {words}
              </span>
            );
          })}
        </span>
      </Cell>
    </tr>
  );
}
