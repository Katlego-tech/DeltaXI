import type { PlayerFacts, PlayerStatus } from "@/lib/api";
import { cn } from "@/lib/utils";

const WORDS: Record<PlayerStatus, string> = {
  a: "Available",
  d: "Doubtful",
  i: "Injured",
  s: "Suspended",
  u: "Unavailable",
  n: "Not in squad",
};

interface StatusPillProps extends Pick<PlayerFacts, "status" | "chance_of_playing_next_round"> {
  /** The pointer of the player these belong to. */
  at: string;
}

/** The chance is FPL's. When FPL gives none, none is shown. */
export function StatusPill({ status, chance_of_playing_next_round: chance, at }: StatusPillProps) {
  const fact = `${at}/status`;
  if (status === "a") {
    return (
      <span data-fact={fact} className="text-muted-foreground">
        {WORDS.a}
      </span>
    );
  }
  return (
    <span
      data-fact={fact}
      className={cn(
        "narrow inline-flex h-5 shrink-0 items-center rounded-chip px-[7px] text-small leading-none font-semibold whitespace-pre",
        status === "d" ? "bg-against-soft text-against-ink" : "bg-against text-destructive-foreground",
      )}
    >
      {WORDS[status]}
      {chance !== null && (
        <>
          {" "}
          <span data-fact={`${at}/chance_of_playing_next_round`}>{chance}%</span>
        </>
      )}
    </span>
  );
}
