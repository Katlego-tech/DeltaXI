import { useMemo, useRef } from "react";
import { NarrativeState } from "@/components/shared/narrative-state";
import { NarrativeText, WrittenBy } from "@/components/shared/narrative-text";
import { Section } from "@/components/shared/section";
import type { StrategyDetailResponse, StrategyId } from "@/lib/api";
import type { NamedLeagues } from "@/lib/words";

export const MEANING = "What it means for you";

const HOW: Record<StrategyId, string> = {
  template: "How template players work",
  differentials: "How differentials work",
  fixture_swings: "How fixture swings work",
  captaincy: "How captaincy works",
  chips: "How chip timing works",
  minileague: "How mini-league tactics work",
};

interface StrategyTextProps {
  strategy: StrategyDetailResponse;
  leagues: NamedLeagues;
  paused: boolean;
  onCheckAgain: () => void;
}

/** Claude's two parts. Without them the first heading stays and says why. */
export function StrategyText({ strategy, leagues, paused, onCheckAgain }: StrategyTextProps) {
  const { gameweek, squad_as_of_gameweek, squad_from_gameweek, strategy_id, facts, verdict, squad_facts, narrative } =
    strategy;
  const documents = useMemo(
    () => ({
      gameweek,
      squad_as_of_gameweek,
      squad_from_gameweek,
      squad: squad_facts,
      strategies: { [strategy_id]: { facts, verdict } },
    }),
    [gameweek, squad_as_of_gameweek, squad_from_gameweek, squad_facts, strategy_id, facts, verdict],
  );
  const heading = useRef<HTMLHeadingElement>(null);

  function checkAgain() {
    // The button gives way to the waiting text, so the focus moves on before it is lost.
    heading.current?.focus();
    onCheckAgain();
  }

  const { application, explanation } = narrative;
  return (
    <div className="min-w-0 space-y-6">
      <Section title={MEANING} headingRef={heading}>
        {application ? (
          <NarrativeText sentences={application} documents={documents} leagues={leagues} />
        ) : (
          <NarrativeState noun="explanation" narrative={narrative} paused={paused} onCheckAgain={checkAgain} />
        )}
      </Section>
      {explanation && (
        <Section title={HOW[strategy_id]}>
          <NarrativeText sentences={explanation} documents={documents} leagues={leagues} tagGeneral={false} />
        </Section>
      )}
      <WrittenBy {...narrative} />
    </div>
  );
}
