import Link from "next/link";
import { Cell, TEXT_LINK } from "@/components/shared/cell";
import { Section } from "@/components/shared/section";
import { StatusPill } from "@/components/shared/status-pill";
import { ValueBar } from "@/components/shared/value-bar";
import type { TemplateFacts as Facts, TemplateLeagueFacts, TemplatePlayer } from "@/lib/api";
import { tenths } from "@/lib/decimal";
import { percent } from "@/lib/format";
import { leagueHref } from "@/lib/href";
import { cn } from "@/lib/utils";
import { BenchTag, Empty, Fact, FactsTable, PlayerCell, PlayerName, ROW } from "./facts-table";
import { RivalFreeHitsNote } from "./rival-free-hits";
import type { FactsProps } from "./strategy-facts";

/** 100.0%, in tenths. */
const EVERYONE = 1_000;

export function TemplateFacts(props: FactsProps<Facts>) {
  const { facts, at, gw, from, nameOf } = props;
  const { threshold, pool_size, owned_count, lacking_count, owned, lacking, leagues } = facts;
  if (pool_size === 0) return (
      <Empty>
        <Fact at={`${at}/pool_size`}>No player</Fact> is owned by{" "}
        <Fact at={`${at}/threshold`}>{percent(threshold)}</Fact> of all managers or more.
      </Empty>
    );
  return (
    <div className="min-w-0">
      <p className="mb-5 text-muted-foreground">
        A template player is owned by at least <Fact at={`${at}/threshold`}>{percent(threshold)}</Fact> of all managers.
      </p>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-8 desk:grid-cols-2 desk:gap-12">
        <Section
          title={
            <>
              You own <Fact at={`${at}/owned_count`}>{owned_count}</Fact> of{" "}
              <Fact at={`${at}/pool_size`}>{pool_size}</Fact>
            </>
          }
        >
          <Players
            {...props}
            name={`You own ${owned_count} of ${pool_size}`}
            players={owned}
            at={`${at}/owned`}
            empty="You own none of them."
          />
        </Section>
        <Section
          title={
            <>
              You lack <Fact at={`${at}/lacking_count`}>{lacking_count}</Fact>
            </>
          }
        >
          <Players
            {...props}
            name={`You lack ${lacking_count}`}
            players={lacking}
            at={`${at}/lacking`}
            empty="You own every template player."
          />
        </Section>
      </div>
      {leagues.length === 0 ? (
        <p className="mt-6 text-muted-foreground">
          The template of each league appears here once a private league has been analysed.
        </p>
      ) : (
        <div className="mt-10 grid grid-cols-[minmax(0,1fr)] gap-8 desk:grid-cols-2 desk:gap-12">
          {leagues.map((league, i) => (
            <League
              key={league.league_id}
              league={league}
              name={nameOf(league.league_id)}
              at={`${at}/leagues/${i}`}
              from={from}
              gw={gw}
            />
          ))}
        </div>
      )}
    </div>
  );
}

interface PlayersProps extends Pick<FactsProps<Facts>, "at" | "from"> {
  name: string;
  players: TemplatePlayer[];
  empty: string;
}

/** Ownership on one scale, from nobody to everybody, so the two lists can be compared. */
function Players({ name, players, at: list, from, empty }: PlayersProps) {
  if (players.length === 0) return <Empty>{empty}</Empty>;
  return (
    <FactsTable name={name} columns={[{ name: "Player" }, { name: "Owned by", width: 180 }]}>
      {players.map((player, i) => {
        const at = `${list}/${i}`;
        return (
          <tr key={player.element_id} role="row" className={ROW}>
            <PlayerCell player={player} at={at} from={from} className="col-span-7">
              <BenchTag slot={player.squad_slot} at={`${at}/squad_slot`} />
              {player.status !== "a" && (
                <StatusPill status={player.status} chance_of_playing_next_round={null} at={at} />
              )}
            </PlayerCell>
            <Cell label="Owned by" className="col-span-5 desk:text-left">
              <ValueBar share={tenths(player.selected_by_percent) / EVERYONE}>
                <Fact at={`${at}/selected_by_percent`}>{percent(player.selected_by_percent)}</Fact>
              </ValueBar>
            </Cell>
          </tr>
        );
      })}
    </FactsTable>
  );
}

interface LeagueProps extends Pick<FactsProps<Facts>, "at" | "from" | "gw"> {
  league: TemplateLeagueFacts;
  name: string;
}

function League({ league, name, at, from, gw }: LeagueProps) {
  const { league_id, league_status, n_entries, expected_entries, threshold, owned_count, pool_size, lacking } = league;
  return (
    <Section
      title={
        <Link href={leagueHref(String(league_id), { gw })} className={cn("block w-fit max-w-full", TEXT_LINK)}>
          <span data-fact={`${at}/league_id`} title={name} className="block truncate">
            {name}
          </span>
        </Link>
      }
    >
      <RivalFreeHitsNote told={league.rival_free_hits} at={at} />
      <p>
        You own <Fact at={`${at}/owned_count`}>{owned_count}</Fact> of <Fact at={`${at}/pool_size`}>{pool_size}</Fact>{" "}
        players with at least <Fact at={`${at}/threshold`}>{percent(threshold)}</Fact> ML-Own.
      </p>
      <p className={cn("text-small", league_status === "partial" ? "text-notice" : "text-muted-foreground")}>
        Computed over <Fact at={`${at}/n_entries`}>{n_entries}</Fact> of{" "}
        <Fact at={`${at}/expected_entries`}>{expected_entries}</Fact> entries.
      </p>
      {lacking.length === 0 ? (
        <p className="mt-3">You lack <Fact at={`${at}/lacking_count`}>none</Fact>.</p>
      ) : (
        <>
          <p className="mt-3 font-semibold">
            You lack <Fact at={`${at}/lacking_count`}>{league.lacking_count}</Fact>
          </p>
          <ul>
            {lacking.map((player, i) => (
              <li key={player.element_id} className="flex min-h-10 items-center justify-between gap-3">
                <PlayerName player={player} at={`${at}/lacking/${i}`} from={from}>
                  {player.status !== "a" && (
                    <StatusPill status={player.status} chance_of_playing_next_round={null} at={`${at}/lacking/${i}`} />
                  )}
                </PlayerName>{" "}
                <span className="narrow">
                  <Fact at={`${at}/lacking/${i}/ml_own_pct`}>{percent(player.ml_own_pct)}</Fact>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Section>
  );
}
