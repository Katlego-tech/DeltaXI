import { moneyChange } from "@/lib/format";
import { cn } from "@/lib/utils";

/** This gameweek's price change, in tenths of £m. The triangle and the word say which way. */
export function PriceChange({ tenths, at }: { tenths: number; at: string }) {
  if (tenths === 0) {
    return (
      <span data-fact={at} className="text-muted-foreground">
        {moneyChange(tenths)}
      </span>
    );
  }
  const up = tenths > 0;
  return (
    <span data-fact={at} className={cn("inline-flex items-center gap-1 font-semibold", up ? "text-mine" : "text-against")}>
      <span
        aria-hidden="true"
        className={cn("h-[7px] w-2 bg-current [clip-path:polygon(50%_0,100%_100%,0_100%)]", !up && "rotate-180")}
      />
      <span className="sr-only">{up ? "up " : "down "}</span>
      {moneyChange(tenths)}
    </span>
  );
}
