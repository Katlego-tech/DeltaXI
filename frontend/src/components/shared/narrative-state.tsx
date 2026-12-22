import type { NarrativeCommon, NarrativeReason } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { TextSkeleton } from "./skeleton";

/** What the text is called, and where the facts are that it would have been written from. */
const FACTS = { summary: "The facts below are complete.", explanation: "The facts on this page are complete." };
export type NarrativeNoun = keyof typeof FACTS;

const PLURAL: Record<NarrativeNoun, string> = { summary: "summaries", explanation: "explanations" };

const why = (noun: NarrativeNoun): Record<NarrativeReason, string> => ({
  no_key: `No ${noun}: no Anthropic key is set. Add one to the backend settings to get written ${PLURAL[noun]}. Everything else on this page works without it.`,
  api_error: `No ${noun}: Claude could not be reached. DeltaXI can try again in about 10 minutes.`,
  refused: `No ${noun}: Claude declined to write one for these facts.`,
  rejected_grounding: `No ${noun}: the text did not match the facts, so it was thrown away.`,
  ceiling_reached: `No ${noun}: this gameweek’s spending limit for ${PLURAL[noun]} is reached.`,
  not_requested: `No ${noun} was asked for.`,
});

interface NarrativeStateProps {
  noun: NarrativeNoun;
  narrative: Pick<NarrativeCommon, "state" | "reason">;
  /** True once the screen has stopped asking whether the text is there. */
  paused: boolean;
  onCheckAgain: () => void;
}

/** What stands in the text's place while there is none. The facts around it are complete. */
export function NarrativeState({ noun, narrative: { state, reason }, paused, onCheckAgain }: NarrativeStateProps) {
  if (state === "generating") {
    return paused ? (
      <>
        <p role="status" className="text-muted-foreground">
          The {noun} is still being written.
        </p>
        <Button variant="secondary" className="mt-3" onClick={onCheckAgain}>
          Check again
        </Button>
      </>
    ) : (
      <>
        <TextSkeleton />
        <p role="status" className="mt-3 text-muted-foreground">
          Claude is writing the {noun}. {FACTS[noun]}
        </p>
      </>
    );
  }
  return (
    <p className="max-w-[660px] rounded-control border border-dashed border-input px-4 py-3.5">
      {why(noun)[reason ?? "not_requested"]}
    </p>
  );
}
