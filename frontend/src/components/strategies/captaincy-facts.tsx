import { Armband } from "@/components/shared/armband";
import { CELL, Cell, FILLED_ROW } from "@/components/shared/cell";
import { FixtureRun } from "@/components/shared/fixture-run";
import { Section } from "@/components/shared/section";
import { StatusPill } from "@/components/shared/status-pill";
import { ValueBar } from "@/components/shared/value-bar";
import type { CaptaincyFacts as Facts, CaptainOption, CurrentCaptain, OwnershipTier } from "@/lib/api";
import { tenths } from "@/lib/decimal";
import { percent } from "@/lib/format";
import { squadFrom } from "@/lib/squad";
import { cn } from "@/lib/utils";
import { type Column, Empty, Fact, FactsTable, PlayerCell, ROW } from "./facts-table";
import type { FactsProps } from "./strategy-facts";

const TIERS: Record<OwnershipTier, string> = {
  template: "Template",
  differential: "Differential",
  other: "In between",
};

const LEAGUE_WIDTH = 100;
const FIGURE = "col-span-3";

export function CaptaincyFacts(props: FactsProps<Facts>) {
  const { facts, at } = props;
  const { options, options_count, captain, gameweek } = facts;
  if (options.length === 0) {
    return (
      <Section title="Your captain options">
        <Empty>There are <Fact at={`${at}/options_count`}>no captain options</Fact> for gameweek{" "}
          <Fact at={`${at}/gameweek`}>{gameweek}</Fact>.</Empty>
      </Section>
    );
  }
  // Every option has the same leagues, in the same order.
  const leagues = options[0]!.leagues;
  // The bars and names give way to the league columns: two of them fit beside the text at 1440 px.
  const [name, bar, fixture, owned, tier] = leagues.length === 0 ? [268, 262, 150, 76, 130] : [230, 150, 140, 70, 114];
  const columns = [
    { name: "Rank", width: 40, right: true, className: "pr-3.5" },
    { name: "Player", width: name },
    { name: "Expected points, by FPL", width: bar },
    { name: "Form", width: 50, right: true },
    { name: (
        <>
          <Fact at={`${at}/gameweek`}>GW{gameweek}</Fact> fixture, FDR
        </>
      ), width: fixture, className: "pl-7" },
    { name: "Owned by", width: owned, right: true },
    { name: "Ownership", width: tier, className: "pl-7" },
    ...leagues.map((league, i) => ({
      // The header stands for this league in every row.
      name: <LeagueLabel league={league} at={options.map((_, row) => `${at}/options/${row}/leagues/${i}`)} />,
      width: LEAGUE_WIDTH,
      right: true,
      className: "pl-3",
    })),
  ] satisfies Column[];
  const minWidth = columns.reduce((sum, { width }) => sum + width, 0);
  // Bars start at zero; the longest is the highest expectation in the list.
  const most = Math.max(1, ...options.map(({ ep_next }) => (ep_next === null ? 0 : tenths(ep_next))));
  return (
    <Section
      title={
        <>
          Your <Fact at={`${at}/options_count`}>{options_count}</Fact> captain options, by FPL expected points
        </>
      }
    >
      {!captain.eligible && (
        <p className="mb-3">
          <Fact at={`${at}/captain/web_name`}>{captain.web_name}</Fact>, your{" "}
          <Fact at={`${at}/squad_from_gameweek`}>GW{squadFrom(facts)}</Fact> captain, is{" "}
          <Fact at={`${at}/captain/eligible`}>not an option</Fact>:{" "}
          <Fact at={`${at}/captain/ineligible_reason`}>{reasonOf(captain.ineligible_reason, gameweek)}</Fact>.
        </p>
      )}
      <FactsTable name="Captain options" columns={columns} minWidth={minWidth}>
        {options.map((option, i) => (
          <OptionRow key={option.element_id} {...props} option={option} index={i} most={most} />
        ))}
      </FactsTable>
      {leagues.length === 0 && (
        <p className="mt-3.5 text-muted-foreground">
          League ownership per option appears here once a private league has been analysed.
        </p>
      )}
    </Section>
  );
}

interface LeagueLabelProps {
  league: CaptainOption["leagues"][number];
  /** The pointers of the league, in each option it is shown for. */
  at: string[];
}

function LeagueLabel({ league: { league_id, league_status }, at }: LeagueLabelProps) {
  const each = (field: string) => at.map((league) => `${league}/${field}`).join(" ");
  return (
    <>
      League <Fact at={each("league_id")}>{league_id}</Fact> ML-EO
      {league_status === "partial" && (
        <>
          , <Fact at={each("league_status")}>partial</Fact>
        </>
      )}
    </>
  );
}

function reasonOf(reason: CurrentCaptain["ineligible_reason"], gameweek: number) {
  switch (reason) {
    case "bench":
      return "on your bench";
    case "status_i":
      return "injured";
    case "status_s":
      return "suspended";
    case "status_u":
      return "unavailable";
    case "status_n":
      return "not in their team’s squad list";
    case "blank":
      return `without a fixture in gameweek ${gameweek}`;
    case null:
      return null;
  }
}

interface OptionRowProps extends FactsProps<Facts> {
  option: CaptainOption;
  index: number;
  most: number;
}

function OptionRow({ facts, squad, at: base, from, option, index, most }: OptionRowProps) {
  const { element_id, rank, ep_next, is_captain, status } = option;
  const at = `${base}/options/${index}`;
  /** My captain's own facts are the ones in this row. */
  const also = (field: string) => (is_captain ? `${base}/captain/${field}` : "");
  const both = (field: string) => `${at}/${field} ${also(field)}`.trim();
  const player = squad.players[element_id];
  return (
    <tr role="row" className={cn(ROW, is_captain && FILLED_ROW)}>
      <td role="cell" className={cn(CELL, "col-span-1 desk:pr-3.5 desk:text-right")}>
        <Fact at={both("rank")}>{rank}</Fact>
      </td>
      <PlayerCell player={option} at={at} alsoAt={also("web_name")} from={from} className="col-span-11">
        <Armband {...option} at={at} />
        {status !== "a" && <StatusPill {...option} at={at} />}
      </PlayerCell>
      <Cell label="Expected points, by FPL" className="col-span-12 desk:text-left">
        <ValueBar
          share={ep_next === null ? null : Math.max(0, tenths(ep_next)) / most}
          tone={index === 0 && rank === 1 ? "mine" : is_captain ? "subject" : "neutral"}
        >
          <Fact at={both("ep_next")}>{ep_next}</Fact>
        </ValueBar>
      </Cell>
      <Cell label="Form" className={cn(FIGURE, "max-desk:col-span-2")}>
        <Fact at={`${at}/form`}>{option.form}</Fact>
      </Cell>
      <Cell label="Fixture, FDR" className="col-span-4 desk:pl-7 desk:text-left">
        <span className="grid grid-cols-[56px_40px] items-end desk:items-center">
          {player ? <FixtureRun player={player} only={facts.gameweek} at={`/squad/players/${element_id}`} /> : <span />}
          <span className="text-right">
            <Fact at={`${at}/g1_avg_fdr`}>{option.g1_avg_fdr}</Fact>
          </span>
        </span>
      </Cell>
      <Cell label="Owned by" className={FIGURE}>
        <Fact at={both("selected_by_percent")}>{percent(option.selected_by_percent)}</Fact>
      </Cell>
      <Cell label="Ownership" className="col-span-3 text-muted-foreground desk:pl-7 desk:text-left">
        <Fact at={`${at}/ownership_tier`}>{TIERS[option.ownership_tier]}</Fact>
      </Cell>
      {option.leagues.map((league, i) => (
        <Cell key={league.league_id} label={<LeagueLabel league={league} at={[`${at}/leagues/${i}`]} />} className="col-span-6">
          <Fact at={`${at}/leagues/${i}/ml_eo_pct`}>{percent(league.ml_eo_pct)}</Fact>{" "}
          <span className="text-small whitespace-nowrap text-muted-foreground desk:block">
            <Fact at={`${at}/leagues/${i}/ml_own_pct`}>{percent(league.ml_own_pct)}</Fact> own
          </span>
        </Cell>
      ))}
    </tr>
  );
}
