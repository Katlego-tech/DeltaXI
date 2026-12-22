import type { FixtureFact, PlayerFacts } from "@/lib/api";
import { cn } from "@/lib/utils";

/** Fixture difficulty by height and tone: harder is taller and darker. */
const BAR = ["", "h-1 bg-fdr-1", "h-2 bg-fdr-2", "h-3 bg-fdr-3", "h-4 bg-fdr-4", "h-5 bg-fdr-5"];

export const RUN_COLUMNS = "grid auto-cols-fr grid-flow-col gap-[3px]";

/** The gameweeks a run covers. FPL stops at the last one, so late in the season there are fewer than five. */
export const gameweeksOf = ({ fixture_counts }: Pick<PlayerFacts, "fixture_counts">) =>
  Object.keys(fixture_counts)
    .map(Number)
    .sort((a, b) => a - b);

/** The header over a column of runs. */
export const RunHeader = ({ of }: { of: Pick<PlayerFacts, "fixture_counts"> }) => (
  <span className={RUN_COLUMNS}>
    {gameweeksOf(of).map((gameweek) => (
      <span key={gameweek}>GW{gameweek} </span>
    ))}
  </span>
);

interface FixtureRunProps {
  player: Pick<PlayerFacts, "fixtures" | "fixture_counts">;
  /** Draws this gameweek alone. */
  only?: number;
  /** The pointer of the player. */
  at: string;
  /** The fixtures a tough run flag cites, by their place in `player.fixtures`. */
  tough?: ReadonlySet<number>;
}

export function FixtureRun({ player, only, at, tough }: FixtureRunProps) {
  const fixtures = player.fixtures.map((fixture, index) => ({ fixture, index }));
  return (
    <div data-fact={only === undefined ? `${at}/fixtures` : undefined} className={RUN_COLUMNS}>
      {(only === undefined ? gameweeksOf(player) : [only]).map((gameweek, column) => {
        const played = fixtures.filter(({ fixture }) => fixture.gameweek === gameweek);
        return (
          <div
            key={gameweek}
            data-fact={`${at}/fixture_counts/${gameweek}`}
            className="grid auto-cols-fr grid-flow-col gap-px"
          >
            {column === 0 && !!tough?.size && <span className="sr-only">Tough run flag. </span>}
            {played.map(({ fixture, index }) => (
              <Fixture
                key={fixture.fixture_id}
                fixture={fixture}
                at={`${at}/fixtures/${index}`}
                shared={played.length > 1}
                line={!tough?.has(index) ? "none" : tough.has(index + 1) ? "joined" : "end"}
              />
            ))}
            {played.length === 0 && (
              <div
                title={`GW${gameweek}, no fixture`}
                className="grid h-[38px] place-items-center border border-dashed border-input text-small [font-stretch:78%]"
              >
                <span className="sr-only">GW{gameweek}: </span>Blank
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

interface FixtureProps {
  fixture: FixtureFact;
  at: string;
  /** Two fixtures share the gameweek's column, so each has half the room. */
  shared: boolean;
  line: "none" | "joined" | "end";
}

function Fixture({ fixture: { gameweek, opponent_short_name, venue, fdr }, at, shared, line }: FixtureProps) {
  return (
    <div
      data-fact={at}
      title={`GW${gameweek}, ${opponent_short_name} ${venue}, difficulty ${fdr}`}
      className={cn(
        "relative flex h-[38px] min-w-0 flex-col justify-between text-small leading-[14px]",
        shared ? "text-[11px] leading-[9px] [font-stretch:62%]" : "[font-stretch:78%]",
        line !== "none" && "after:absolute after:-bottom-[5px] after:left-0 after:h-0.5 after:bg-against",
        line === "joined" && "after:-right-[3px]",
        line === "end" && "after:right-0",
      )}
    >
      <span className="sr-only">
        GW{gameweek}: {opponent_short_name} {venue === "H" ? "at home" : "away"}, difficulty {fdr}.{" "}
      </span>
      <span aria-hidden="true" className="whitespace-nowrap">
        <span data-fact={`${at}/opponent_short_name`}>{opponent_short_name}</span>
        {shared ? <br /> : " "}
        <span data-fact={`${at}/venue`} className="text-muted-foreground">
          {venue}
        </span>
      </span>
      <span aria-hidden="true" data-fact={`${at}/fdr`} className={cn("block", BAR[fdr])} />
    </div>
  );
}
