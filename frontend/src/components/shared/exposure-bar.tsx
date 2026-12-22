import type { CSSProperties } from "react";
import { hundredths } from "@/lib/decimal";
import { netExposure } from "@/lib/format";
import { cn } from "@/lib/utils";

/** The scale is symmetric and never narrower than this many hundredths of a point: ±100.00. */
const SMALLEST_SPAN = 10_000;

/** The largest exposure of the page, either way, in hundredths. All its bars share it. */
export const exposureSpan = (values: string[]) =>
  values.reduce((span, value) => Math.max(span, Math.abs(hundredths(value))), SMALLEST_SPAN);

/** The longest bar stops 64 px before the edge, where its figure goes. */
const REACH = "calc(var(--share) * (50% - 64px))";

/**
 * A net exposure drawn from a zero line: to the left it helps the league, to the right it helps me.
 * Side and sign say it as well as the colour, and the figure is always there.
 */
export function ExposureBar({ value, span }: { value: string; span: number }) {
  const points = hundredths(value);
  const side = points < 0 ? "against" : points > 0 ? "mine" : undefined;
  return (
    <div
      data-bar={side}
      className="relative h-[18px] before:absolute before:-inset-y-1 before:left-1/2 before:w-px before:bg-neutral-mark desk:before:-inset-y-[9px]"
      style={{ "--share": Math.abs(points) / span, "--reach": REACH } as CSSProperties}
    >
      {side && (
        <span
          aria-hidden="true"
          className={cn(
            "absolute inset-y-0 w-(--reach)",
            side === "against" ? "right-1/2 bg-against" : "left-[calc(50%+1px)] bg-mine",
          )}
        />
      )}
      <span
        className={cn(
          "absolute px-[7px] leading-[18px] font-[650] whitespace-nowrap",
          side === "against" ? "right-[calc(50%+var(--reach))] text-against" : "left-[calc(50%+var(--reach))]",
          side === "mine" && "text-mine",
          !side && "font-normal text-muted-foreground",
        )}
      >
        {netExposure(value)}
      </span>
    </div>
  );
}
