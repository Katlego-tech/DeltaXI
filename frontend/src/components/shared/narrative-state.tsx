import type { NarrativeCommon, NarrativeReason } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { TextSkeleton } from "./skeleton";

const WHY: Record<NarrativeReason, string> = {
  no_key:
    "No summary: no Anthropic key is set. Add one to the backend settings to get written summaries. Everything else on this page works without it.",
  api_error: "No summary: Claude could not be reached. DeltaXI can try again in about 10 minutes.",
  refused: "No summary: Claude declined to write one for these facts.",
  rejected_grounding: "No summary: the text did not match the facts, so it was thrown away.",
  ceiling_reached: "No summary: this gameweek’s spending limit for summaries is reached.",
  not_requested: "No summary was asked for.",
};

interface NarrativeStateProps {
  narrative: Pick<NarrativeCommon, "state" | "reason">;
  /** True once the screen has stopped asking whether the text is there. */
  paused: boolean;
  onCheckAgain: () => void;
}

/** What stands in the text's place while there is none. The facts around it are complete. */
export function NarrativeState({ narrative: { state, reason }, paused, onCheckAgain }: NarrativeStateProps) {
  if (state === "generating") {
    return paused ? (
      <>
        <p role="status" className="text-muted-foreground">
          The summary is still being written.
        </p>
        <Button variant="secondary" className="mt-3" onClick={onCheckAgain}>
          Check again
        </Button>
      </>
    ) : (
      <>
        <TextSkeleton />
        <p role="status" className="mt-3 text-muted-foreground">
          Claude is writing the summary. The facts below are complete.
        </p>
      </>
    );
  }
  return (
    <p className="max-w-[660px] rounded-control border border-dashed border-input px-4 py-3.5">
      {WHY[reason ?? "not_requested"]}
    </p>
  );
}
