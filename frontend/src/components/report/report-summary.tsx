import { NarrativeState } from "@/components/shared/narrative-state";
import { NarrativeText, WrittenBy } from "@/components/shared/narrative-text";
import { TextSkeleton } from "@/components/shared/skeleton";
import type { ReportResponse } from "@/lib/api";
import { useMemo } from "react";
import { Section } from "./section";

interface ReportSummaryProps {
  report: ReportResponse;
  paused: boolean;
  onCheckAgain: () => void;
}

export function ReportSummary({ report: { facts, counts, narrative }, paused, onCheckAgain }: ReportSummaryProps) {
  const documents = useMemo(() => ({ squad: facts, counts }), [facts, counts]);
  return (
    <Section title="Summary">
      {narrative.sentences ? (
        <>
          <NarrativeText sentences={narrative.sentences} documents={documents} />
          <WrittenBy {...narrative} />
        </>
      ) : (
        <NarrativeState narrative={narrative} paused={paused} onCheckAgain={onCheckAgain} />
      )}
    </Section>
  );
}

export const ReportSummarySkeleton = () => (
  <Section title="Summary">
    <TextSkeleton />
  </Section>
);
