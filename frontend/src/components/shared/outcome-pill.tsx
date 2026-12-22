import type { VerdictOutcome } from "@/lib/api";
import { cn } from "@/lib/utils";

const OUTCOMES: Record<VerdictOutcome, [words: string, colours: string]> = {
  on_track: ["On track", "bg-mine-soft text-mine"],
  consider_action: ["Consider action", "bg-foreground text-card"],
  not_applicable: ["Not applicable", "bg-secondary text-foreground"],
  needs_league_data: ["Needs league data", "bg-notice-soft text-notice"],
};

/** What a verdict asks of me, in words and in the colour of its kind. */
export function OutcomePill({ outcome, at, className }: { outcome: VerdictOutcome; at?: string; className?: string }) {
  const [words, colours] = OUTCOMES[outcome];
  return (
    <span
      data-fact={at}
      className={cn(
        "narrow inline-flex h-5 shrink-0 items-center rounded-chip px-[7px] text-small leading-none font-semibold whitespace-nowrap",
        colours,
        className,
      )}
    >
      {words}
    </span>
  );
}
