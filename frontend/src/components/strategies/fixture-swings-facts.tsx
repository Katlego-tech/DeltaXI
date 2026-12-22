import type { ReactNode } from "react";
import { CELL, Cell, ROW_NAME } from "@/components/shared/cell";
import { Section } from "@/components/shared/section";
import type { FixtureSwingsFacts as Facts, SwingPlayer, TeamSwing } from "@/lib/api";
import { signedDecimal } from "@/lib/format";
import { cn } from "@/lib/utils";
import { BenchTag, Empty, Fact, FactsTable, PlayerName, ROW } from "./facts-table";
import type { FactsProps } from "./strategy-facts";

const TONES: Record<TeamSwing["direction"], string> = { easier: "text-mine", harder: "text-against" };

export function FixtureSwingsFacts({ facts, at, from }: FactsProps<Facts>) {
  const { threshold, teams_evaluated, prev_window_gameweeks, next_window_gameweeks, swings } = facts;
  const previous = (
    <>
      Previous <Fact at={`${at}/prev_window_gameweeks`}>{prev_window_gameweeks}</Fact>
    </>
  );
  const next = (
    <>
      Next <Fact at={`${at}/next_window_gameweeks`}>{next_window_gameweeks}</Fact>
    </>
  );
  return (
    <div className="min-w-0 space-y-8">
      <Section title="Teams whose fixtures swing">
        <p className="mb-4 text-muted-foreground">
          <Fact at={`${at}/teams_evaluated`}>{teams_evaluated}</Fact> teams compared. A swing is a change of at least{" "}
          <Fact at={`${at}/threshold`}>{threshold}</Fact> in average FDR.
        </p>
        {swings.length === 0 ? (
          <Empty>
            <Fact at={`${at}/swings_count`}>No team’s</Fact> fixtures swing by{" "}
            <Fact at={`${at}/threshold`}>{threshold}</Fact> or more.
          </Empty>
        ) : (
          <div className="desk:max-w-[620px]">
            <FactsTable
              name="Teams whose fixtures swing"
              columns={[
                { name: "Team" },
                { name: previous, width: 120, right: true },
                { name: next, width: 120, right: true },
                { name: "Change", width: 180, right: true },
              ]}
            >
              {swings.map((swing, i) => (
                <SwingRow key={swing.team_id} swing={swing} at={`${at}/swings/${i}`} previous={previous} next={next} />
              ))}
            </FactsTable>
          </div>
        )}
      </Section>
      {swings.length > 0 && (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-8 desk:grid-cols-2 desk:gap-12">
          <Side title="On the right side" players={facts.right_side} at={`${at}/right_side`} from={from} tone="easier" />
          <Side title="On the wrong side" players={facts.wrong_side} at={`${at}/wrong_side`} from={from} tone="harder" />
        </div>
      )}
    </div>
  );
}

interface SwingRowProps {
  swing: TeamSwing;
  at: string;
  previous: ReactNode;
  next: ReactNode;
}

function SwingRow({ swing, at, previous, next }: SwingRowProps) {
  const { team_short_name, prev5_avg_fdr, next5_avg_fdr, delta, direction } = swing;
  return (
    <tr role="row" className={ROW}>
      <th role="rowheader" scope="row" className={cn(CELL, ROW_NAME, "col-span-12")}>
        <Fact at={`${at}/team_short_name`}>{team_short_name}</Fact>
      </th>
      <Cell label={previous} className="col-span-4">
        <Fact at={`${at}/prev5_avg_fdr`}>{prev5_avg_fdr}</Fact>
      </Cell>
      <Cell label={next} className="col-span-4">
        <Fact at={`${at}/next5_avg_fdr`}>{next5_avg_fdr}</Fact>
      </Cell>
      <Cell label="Change" className="col-span-4">
        <span data-fact={`${at}/delta ${at}/direction`} className={cn("font-[650]", TONES[direction])}>
          {signedDecimal(delta)} {direction}
        </span>
      </Cell>
    </tr>
  );
}

interface SideProps extends Pick<FactsProps<Facts>, "at" | "from"> {
  title: string;
  players: SwingPlayer[];
  tone: TeamSwing["direction"];
}

/** My players whose teams swing one way, the bench included. */
const Side = ({ title, players, at: list, from, tone }: SideProps) => (
  <Section title={title}>
    {players.length === 0 ? (
      <p className="text-muted-foreground">None of your players.</p>
    ) : (
      <ul>
        {players.map((player, i) => {
          const at = `${list}/${i}`;
          return (
            <li
              key={player.element_id}
              className="flex min-h-12 items-center justify-between gap-3 border-t border-rule first:border-t-0"
            >
              <PlayerName player={player} at={at} from={from}>
                <BenchTag slot={player.squad_slot} at={`${at}/squad_slot`} />
              </PlayerName>
              <Fact at={`${at}/delta`} className={cn("narrow font-[650]", TONES[tone])}>
                {signedDecimal(player.delta)}
              </Fact>
            </li>
          );
        })}
      </ul>
    )}
  </Section>
);
