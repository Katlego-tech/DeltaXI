import { OutcomePill } from "@/components/shared/outcome-pill";
import type { Verdict } from "@/lib/api";

/** The verdict in the backend's own words. */
export function VerdictLine({ verdict: { strategy_id, outcome, summary } }: { verdict: Verdict }) {
  const at = `/strategies/${strategy_id}/verdict`;
  return (
    <div className="mt-3.5 mb-8 desk:flex desk:items-start desk:gap-3.5">
      <OutcomePill outcome={outcome} at={`${at}/outcome`} className="max-desk:mb-2 desk:mt-[3px]" />
      <p data-fact={`${at}/summary`} className="max-w-[72ch] text-lead">
        {summary}
      </p>
    </div>
  );
}
