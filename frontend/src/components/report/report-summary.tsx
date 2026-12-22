import { NarrativeState } from "@/components/shared/narrative-state";
import { NarrativeText, WrittenBy } from "@/components/shared/narrative-text";
import { TextSkeleton } from "@/components/shared/skeleton";
import type { ReportResponse } from "@/lib/api";
import { useMemo, useRef } from "react";
import { Section } from "@/components/shared/section";

interface ReportSummaryProps {
  report: ReportResponse;
  paused: boolean;
  onCheckAgain: () => void;
}

export function ReportSummary({ report, paused, onCheckAgain }: ReportSummaryProps) {
  const { gameweek, squad_as_of_gameweek, squad_from_gameweek, facts, counts, narrative } = report;
  const documents = useMemo(
    () => ({ gameweek, squad_as_of_gameweek, squad_from_gameweek, squad: facts, counts }),
    [gameweek, squad_as_of_gameweek, squad_from_gameweek, facts, counts],
  );
  const heading = useRef<HTMLHeadingElement>(null);

  function checkAgain() {
    // The button gives way to the waiting text, so the focus moves on before it is lost.
    heading.current?.focus();
    onCheckAgain();
  }

  return (
    <Section title="Summary" headingRef={heading}>
      {narrative.sentences ? (
        <>
          <NarrativeText sentences={narrative.sentences} documents={documents} />
          <WrittenBy {...narrative} />
        </>
      ) : (
        <NarrativeState noun="summary" narrative={narrative} paused={paused} onCheckAgain={checkAgain} />
      )}
    </Section>
  );
}

export const ReportSummarySkeleton = () => (
  <Section title="Summary">
    <TextSkeleton />
  </Section>
);
