import type { PlayerFacts } from "@/lib/api";
import { cn } from "@/lib/utils";

interface ArmbandProps extends Pick<PlayerFacts, "is_captain" | "is_vice_captain">, Partial<Pick<PlayerFacts, "multiplier">> {
  /** The pointer of the player who may wear it. */
  at: string;
}

export function Armband({ is_captain, is_vice_captain, multiplier, at }: ArmbandProps) {
  if (!is_captain && !is_vice_captain) return null;
  const [letters, words] = !is_captain
    ? ["V", "Vice-captain"]
    : multiplier === 3
      ? ["TC", "Triple captain"]
      : ["C", "Captain"];
  return (
    <span data-fact={`${at}/${is_captain ? "is_captain" : "is_vice_captain"}`} className="inline-flex rounded-full">
      <span
        role="img"
        aria-label={words}
        data-fact={multiplier === undefined ? undefined : `${at}/multiplier`}
        className={cn(
          "narrow inline-grid h-[18px] min-w-[18px] place-items-center rounded-full border-[1.5px] border-foreground px-[3px] text-[11px] leading-none font-bold",
          is_captain && "bg-foreground text-card",
        )}
      >
        {letters}
      </span>
    </span>
  );
}
