import type { CSSProperties } from "react";
import type { FixtureFact, PlayerFacts } from "@/lib/api";
import { dayTimeOnly } from "@/lib/format";
import { cn } from "@/lib/utils";
import { gameweeksOf } from "./fixture-run";

/** The same tones as in a fixture run. The figure stands on them, so it changes with the tone. */
const TONE = [
  "",
  "bg-fdr-1 text-foreground",
  "bg-fdr-2 text-foreground",
  "bg-fdr-3 text-foreground",
  "bg-fdr-4 text-card",
  "bg-fdr-5 text-card",
];

export const TERRAIN = "grid auto-cols-fr grid-flow-col items-end gap-[3px] [--step:22px] desk:gap-1.5 desk:[--step:34px]";

/** A player's coming gameweeks at full size: harder is taller and darker. */
export function FixtureTerrain({ player }: { player: PlayerFacts }) {
  return (
    <ol className={TERRAIN}>
      {gameweeksOf(player).map((gameweek) => {
        const played = player.fixtures.filter((fixture) => fixture.gameweek === gameweek);
        return (
          <li key={gameweek} className="grid min-w-0 auto-cols-fr grid-flow-col items-end gap-px">
            {played.map((fixture) => (
              <Fixture key={fixture.fixture_id} {...fixture} />
            ))}
            {played.length === 0 && (
              <div>
                <p className="text-small text-muted-foreground">GW{gameweek}</p>
                <p className="mt-2 grid h-(--step) place-items-center border border-dashed border-input text-small">Blank</p>
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function Fixture({ gameweek, opponent_short_name, venue, kickoff_time, fdr }: FixtureFact) {
  const kickoff = kickoff_time === null ? "Time not set" : dayTimeOnly(kickoff_time);
  return (
    <div className="min-w-0">
      <span className="sr-only">
        GW{gameweek}: {opponent_short_name} {venue === "H" ? "at home" : "away"}, {kickoff}, difficulty {fdr}.{" "}
      </span>
      <div aria-hidden="true">
        <p className="text-small text-muted-foreground max-desk:[font-stretch:var(--narrow)]">GW{gameweek}</p>
        <p className="font-[650] desk:text-section">
          {opponent_short_name} {venue}
        </p>
        <p className="text-[11px] leading-[13px] text-muted-foreground [font-stretch:70%] desk:text-small desk:[font-stretch:var(--narrow)]">
          {kickoff}
        </p>
        <p
          data-fdr=""
          className={cn("mt-2 h-[calc(var(--fdr)*var(--step))] px-1.5 py-1 text-right font-[650] desk:px-[9px] desk:py-1.5", TONE[fdr])}
          style={{ "--fdr": fdr } as CSSProperties}
        >
          {fdr}
        </p>
      </div>
    </div>
  );
}
