import { Fragment } from "react";
import { CELL, Cell, ROW_NAME } from "@/components/shared/cell";
import { PlayerLink } from "@/components/shared/player-link";
import { Section } from "@/components/shared/section";
import type { ChipAvailable, ChipsFacts as Facts, SpecialGameweek } from "@/lib/api";
import { cn } from "@/lib/utils";
import { CHIPS } from "@/lib/words";
import { Empty, Fact, FactsTable, ROW } from "./facts-table";
import type { FactsProps } from "./strategy-facts";

export function ChipsFacts(props: FactsProps<Facts>) {
  const { facts, at } = props;
  const { gameweek, chips_count, chips_available, scan_through_gameweek } = facts;
  if (chips_available.length === 0) return (
      <Empty>
        You have <Fact at={`${at}/chips_count`}>no chips</Fact> available in gameweek{" "}
        <Fact at={`${at}/gameweek`}>{gameweek}</Fact>.
      </Empty>
    );
  const chips = chips_count === 1 ? "chip" : "chips";
  return (
    <div className="min-w-0 space-y-8">
      <Section
        title={
          <>
            Your <Fact at={`${at}/chips_count`}>{chips_count}</Fact> {chips}
          </>
        }
      >
        <div className="desk:max-w-[620px]">
          <FactsTable
            name={`Your ${chips_count} ${chips}`}
            columns={[
              { name: "Chip" },
              { name: "Can be played", width: 160 },
              { name: "Gameweeks left", width: 240 },
            ]}
          >
            {chips_available.map((chip, i) => (
              <ChipRow key={chip.name} chip={chip} at={`${at}/chips_available/${i}`} />
            ))}
          </FactsTable>
        </div>
      </Section>
      {scan_through_gameweek !== null && <SpecialGameweeks {...props} through={scan_through_gameweek} />}
    </div>
  );
}

const ChipRow = ({ chip, at }: { chip: ChipAvailable; at: string }) => (
  <tr role="row" className={ROW}>
    <th role="rowheader" scope="row" className={cn(CELL, ROW_NAME, "col-span-12")}>
      <Fact at={`${at}/name`}>{CHIPS[chip.name]}</Fact>
    </th>
    <Cell label="Can be played" className="col-span-5 desk:text-left">
      <Fact at={`${at}/window_start_gameweek`}>GW{chip.window_start_gameweek}</Fact> to{" "}
      <Fact at={`${at}/window_stop_gameweek`}>GW{chip.window_stop_gameweek}</Fact>
    </Cell>
    <Cell label="Gameweeks left" className="col-span-7 desk:text-left">
      <Fact at={`${at}/gameweeks_left`}>{chip.gameweeks_left}</Fact>
      {chip.expires_this_gameweek && (
        <>
          {" "}
          <Fact at={`${at}/expires_this_gameweek`} className="ml-2 font-[650]">
            Expires this gameweek
          </Fact>
        </>
      )}
    </Cell>
  </tr>
);

function SpecialGameweeks({ facts, squad, at, from, through }: FactsProps<Facts> & { through: number }) {
  const { special_gameweeks: special, unscheduled_fixture_count: unscheduled } = facts;
  const until = <Fact at={`${at}/scan_through_gameweek`}>GW{through}</Fact>;
  return (
    <Section title="Blank and double gameweeks">
      <p className="text-muted-foreground">
        {special.length === 0 ? (
          <>
            <Fact at={`${at}/special_gameweeks`}>No blank or double gameweek</Fact> is scheduled up to {until}.
          </>
        ) : <>Scheduled up to {until}.</>}{" "}
        <Fact at={`${at}/unscheduled_fixture_count`}>
          {unscheduled === 0
            ? "Every fixture has a gameweek."
            : `${unscheduled} ${unscheduled === 1 ? "fixture has" : "fixtures have"} no gameweek yet.`}
        </Fact>
      </p>
      {special.length > 0 && (
        <ul className="mt-2">
          {special.map((row, i) => (
            <Special key={`${row.gameweek} ${row.kind}`} row={row} at={`${at}/special_gameweeks/${i}`} squad={squad} from={from} />
          ))}
        </ul>
      )}
    </Section>
  );
}

function Special({ row, squad, at, from }: Pick<FactsProps<Facts>, "squad" | "at" | "from"> & { row: SpecialGameweek }) {
  const { gameweek, kind, team_short_names, squad_player_ids, squad_player_count } = row;
  const players = squad_player_ids.flatMap((id, place) => {
    const player = squad.players[id];
    return player ? [{ player, place }] : [];
  });
  return (
    <li className="border-t border-rule py-3 first:border-t-0 desk:grid desk:grid-cols-[120px_minmax(0,1fr)] desk:gap-x-6">
      <p className={ROW_NAME}>
        <Fact at={`${at}/gameweek`}>GW{gameweek}</Fact> <Fact at={`${at}/kind`}>{kind}</Fact>
      </p>{" "}
      <div>
        <p>
          <Fact at={`${at}/team_short_names`}>{team_short_names.join(", ")}</Fact>
        </p>{" "}
        <p className="text-muted-foreground">
          <Fact at={`${at}/squad_player_count`} className="text-foreground">
            {squad_player_count}
          </Fact>{" "}
          of your players
          {players.length > 0 && ": "}
          {players.map(({ player, place }, i) => (
            <Fragment key={player.element_id}>
              {i > 0 && ", "}
              <span data-fact={`${at}/squad_player_ids/${place} /squad/players/${player.element_id}/web_name`}>
                <PlayerLink player={player} from={from} className="text-body text-foreground" />
              </span>
            </Fragment>
          ))}
        </p>
      </div>
    </li>
  );
}
