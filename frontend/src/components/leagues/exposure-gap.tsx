import type { LeagueAssetOut } from "@/lib/api";
import { hundredths } from "@/lib/decimal";
import { cn } from "@/lib/utils";

const STEP = 5_000;
const SMALLEST_SCALE = 20_000;
/** What one multiplier is worth on the scale: 100%. */
const ONE = 10_000;

/** The scale's end in hundredths of a percent: the next 50% at or above the largest ML-EO, at least 200%. */
export const gapScale = (threats: LeagueAssetOut[]) =>
  threats.reduce((end, { ml_eo_pct }) => Math.max(end, Math.ceil(hundredths(ml_eo_pct) / STEP) * STEP), SMALLEST_SCALE);

const place = (value: number, scale: number) => `${(value / scale) * 100}%`;

/** The scale's own labels, one every 50%. */
export function GapScale({ scale }: { scale: number }) {
  const ticks = Array.from({ length: scale / STEP + 1 }, (_, i) => i * STEP);
  return (
    <span className="relative block h-4">
      {ticks.map((tick, i) => (
        <span
          key={tick}
          className={cn("absolute", i === ticks.length - 1 ? "-translate-x-full" : i > 0 && "-translate-x-1/2")}
          style={{ left: place(tick, scale) }}
        >
          {tick / 100}%{" "}
        </span>
      ))}
    </span>
  );
}

const MARK = "absolute top-[3px] -ml-[7px] size-3.5 rounded-full";
const RING = "border-[3px] border-mine bg-card";
const DOT = "bg-against";

/** Me (the ring) and the league (the dot) on one scale. The row's cells give both as figures. */
export function ExposureGap({ asset, scale }: { asset: LeagueAssetOut; scale: number }) {
  const me = asset.my_multiplier * ONE;
  const league = hundredths(asset.ml_eo_pct);
  return (
    <div
      aria-hidden="true"
      className="relative h-5 before:absolute before:inset-x-0 before:top-[9px] before:h-0.5 before:bg-rule"
    >
      <span
        className="absolute top-2 h-1 bg-against/32"
        style={{ left: place(me, scale), width: place(league - me, scale) }}
      />
      <span data-mark="me" className={cn(MARK, RING)} style={{ left: place(me, scale) }} />
      <span data-mark="league" className={cn(MARK, DOT)} style={{ left: place(league, scale) }} />
    </div>
  );
}

const KEY = "mr-1.5 inline-block size-3 rounded-full align-[-1px]";

export function GapKey({ scale }: { scale: number }) {
  return (
    <p className="mt-[18px] max-w-[80ch] desk:mt-2.5 text-muted-foreground">
      <span aria-hidden="true" className={cn(KEY, RING)} />
      <span className="sr-only">Ring, </span>you: 100% times your multiplier.{" "}
      <span aria-hidden="true" className={cn(KEY, DOT, "ml-3")} />
      <span className="sr-only">Dot, </span>league: effective ownership (ML-EO). The gap between them is your net
      exposure, in percentage points. <span className="desk:hidden">Each line runs from 0% to {scale / 100}%.</span>
    </p>
  );
}
