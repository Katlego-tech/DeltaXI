import Link from "next/link";
import type { ReactNode } from "react";
import { CELL, Cell, TEXT_LINK } from "@/components/shared/cell";
import { ExposureBar, exposureSpan } from "@/components/shared/exposure-bar";
import { Figure, Figures } from "@/components/shared/figures";
import { Section } from "@/components/shared/section";
import type { DiffRow, MiniLeagueFacts as Facts } from "@/lib/api";
import { integer, multiplier, percent } from "@/lib/format";
import { leagueHref, type View } from "@/lib/href";
import { cn } from "@/lib/utils";
import { Fact, FactsTable, PlayerCell, ROW } from "./facts-table";
import { RivalFreeHitsNote } from "./rival-free-hits";
import type { FactsProps } from "./strategy-facts";

export function MiniLeagueFacts(props: FactsProps<Facts>) {
  return (
    <div className="min-w-0 space-y-8">
      <RivalFreeHitsNote told={props.facts.rival_free_hits} at={props.at} />
      <Gap {...props} />
      <Threats {...props} />
      <Differences {...props} />
    </div>
  );
}

function Gap({ facts, at }: FactsProps<Facts>) {
  const { i_am_leader, lead_over_second, compared_against, league_status, n_entries, expected_entries } = facts;
  return (
    <Section title="The gap">
      <Figures className="grid-cols-2 desk:grid-cols-[repeat(6,auto)] desk:justify-between">
        <Figure label="Your rank">
          <Fact at={`${at}/my_rank`}>{integer(facts.my_rank)}</Fact>
        </Figure>
        <Figure label="Your points">
          <Fact at={`${at}/my_total`}>{integer(facts.my_total)}</Fact>
        </Figure>
        {!i_am_leader && (
          <>
            <Figure label="Leader’s points">
              <Fact at={`${at}/leader_total`}>{integer(facts.leader_total)}</Fact>
            </Figure>
            <Figure label="Behind the leader">
              <Fact at={`${at}/gap`}>{integer(facts.gap)}</Fact>
            </Figure>
          </>
        )}
        {lead_over_second !== null && (
          <Figure label="Ahead of second place">
            <Fact at={`${at}/lead_over_second`}>{integer(lead_over_second)}</Fact>
          </Figure>
        )}
        <Figure label="Gameweeks left">
          <Fact at={`${at}/gameweeks_remaining`}>{facts.gameweeks_remaining}</Fact>
        </Figure>
        {!i_am_leader && (
          <Figure label="Needed per gameweek">
            <Fact at={`${at}/points_per_gw_needed`}>{facts.points_per_gw_needed}</Fact>
          </Figure>
        )}
      </Figures>
      <div className="mt-4 text-muted-foreground">
        {compared_against === null && <p>You are the only entry in this league.</p>}
        {!i_am_leader && (
          <p>
            From <Fact at={`${at}/chase_threshold`}>{facts.chase_threshold}</Fact> points per gameweek, chasing means
            taking risk.
          </p>
        )}
        {n_entries === null || expected_entries === null ? (
          <p className="text-notice">League ownership has not been worked out for this league yet.</p>
        ) : (
          <p className={league_status === "partial" ? "text-notice" : undefined}>
            League ownership as of{" "}
            <Fact at={`${at}/squad_as_of_gameweek`}>GW{facts.squad_as_of_gameweek}</Fact>, computed over{" "}
            <Fact at={`${at}/n_entries`}>{n_entries}</Fact> of{" "}
            <Fact at={`${at}/expected_entries`}>{expected_entries}</Fact> entries.
          </p>
        )}
      </div>
    </Section>
  );
}

/** The whole table is on the league's own screen. */
const LeagueLink = ({ facts, gw, view, children }: Pick<FactsProps<Facts>, "facts" | "gw"> & { view: View; children: ReactNode }) => (
  <p className="mt-3">
    <Link href={leagueHref(String(facts.league_id), { view, gw })} className={TEXT_LINK}>
      {children}
    </Link>
  </p>
);

function Threats({ facts, at: base, from, gw }: FactsProps<Facts>) {
  const { rank_threats: threats } = facts;
  const span = exposureSpan(threats.map(({ net_exposure_pp }) => net_exposure_pp));
  return (
    <Section title="Biggest rank threats">
      {threats.length === 0 ? (
        <p className="text-muted-foreground">No rank threats to show.</p>
      ) : (
        <FactsTable
          name="Biggest rank threats"
          columns={[
            { name: "Player" },
            { name: "ML-Own", width: 90, right: true },
            { name: "ML-EO", width: 90, right: true },
            { name: "You", width: 70, right: true },
            { name: "Net exposure, pp", width: 400, className: "pl-9 text-center" },
          ]}
        >
          {threats.map((threat, i) => {
            const at = `${base}/rank_threats/${i}`;
            return (
              <tr key={threat.element_id} role="row" className={ROW}>
                <PlayerCell player={threat} at={at} from={from} className="col-span-12" />
                <Cell label="ML-Own" className="col-span-4">
                  <Fact at={`${at}/ml_own_pct`}>{percent(threat.ml_own_pct)}</Fact>
                </Cell>
                <Cell label="ML-EO" className="col-span-4">
                  <Fact at={`${at}/ml_eo_pct`}>{percent(threat.ml_eo_pct)}</Fact>
                </Cell>
                <Cell label="You" className="col-span-4">
                  <Fact at={`${at}/my_multiplier`}>{multiplier(threat.my_multiplier)}</Fact>
                </Cell>
                <td role="cell" className={cn(CELL, "col-span-12 desk:pl-9")}>
                  <span className="text-small text-muted-foreground desk:sr-only">Net exposure, pp </span>
                  <div data-fact={`${at}/net_exposure_pp`}>
                    <ExposureBar value={threat.net_exposure_pp} span={span} />
                  </div>
                </td>
              </tr>
            );
          })}
        </FactsTable>
      )}
      <LeagueLink facts={facts} gw={gw} view="threat">
        See the threat table
      </LeagueLink>
    </Section>
  );
}

function Differences({ facts, at, from, gw }: FactsProps<Facts>) {
  const { differentials_vs_leader: rows, compared_against } = facts;
  const second = compared_against === "second";
  const title = `Where you differ from ${second ? "second place" : "the leader"}`;
  return (
    <Section title={title}>
      {rows.length === 0 ? (
        <p className="text-muted-foreground">No differences to show.</p>
      ) : (
        <div className="desk:max-w-[480px]">
          <FactsTable
            name={title}
            columns={[
              { name: "Player" },
              { name: "You", width: 90, right: true },
              { name: second ? "Second" : "Leader", width: 90, right: true },
            ]}
          >
            {rows.map((row, i) => (
              <DifferenceRow
                key={row.element_id}
                row={row}
                rival={second ? "Second" : "Leader"}
                at={`${at}/differentials_vs_leader/${i}`}
                from={from}
              />
            ))}
          </FactsTable>
        </div>
      )}
      <LeagueLink facts={facts} gw={gw} view="radar">
        See the differential radar
      </LeagueLink>
    </Section>
  );
}

const DifferenceRow = ({ row, rival, at, from }: Pick<FactsProps<Facts>, "at" | "from"> & { row: DiffRow; rival: string }) => (
  <tr role="row" className={ROW}>
    <PlayerCell player={row} at={at} from={from} className="col-span-6" />
    <Cell label="You" className="col-span-3">
      <Fact at={`${at}/my_multiplier`}>{multiplier(row.my_multiplier)}</Fact>
    </Cell>
    <Cell label={rival} className="col-span-3">
      <Fact at={`${at}/rival_multiplier`}>{multiplier(row.rival_multiplier)}</Fact>
    </Cell>
  </tr>
);
