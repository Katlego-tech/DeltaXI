import type { CSSProperties, ReactNode } from "react";
import { cn } from "@/lib/utils";

const TONES = { mine: "bg-mine", subject: "bg-foreground", neutral: "bg-neutral-mark" };

interface ValueBarProps {
  /** The bar's length as a share of the longest one there can be; null draws none. */
  share: number | null;
  tone?: keyof typeof TONES;
  /** The figure, which stands at the bar's end. */
  children: ReactNode;
}

/** A value drawn from zero. The longest bar leaves 72 px for its figure. */
export const ValueBar = ({ share, tone = "neutral", children }: ValueBarProps) => (
  <span className="flex items-center gap-2">
    {share !== null && (
      <span
        aria-hidden="true"
        data-bar={tone}
        className={cn("h-4 w-[calc(var(--share)*(100%-72px))] shrink-0", TONES[tone])}
        style={{ "--share": share } as CSSProperties}
      />
    )}
    <span className="font-[650]">{children}</span>
  </span>
);
