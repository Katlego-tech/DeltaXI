import Link from "next/link";
import { leagueHref, type View } from "./league-href";

export const VIEW_TITLES: Record<View, string> = { radar: "Differential radar", threat: "Threat table" };

/** The two views are links, so each has an address. */
export function LeagueTabs({ id, view, gw }: { id: string; view: View; gw: string | null }) {
  return (
    <nav aria-label="League views" className="mt-[18px] mb-6 flex gap-6 border-b border-border">
      {(["radar", "threat"] as const).map((each) => (
        <Link
          key={each}
          href={leagueHref(id, { view: each, gw })}
          scroll={false}
          aria-current={each === view ? "page" : undefined}
          className="-mb-px border-b-2 border-transparent pt-2 pb-[9px] font-[550] text-muted-foreground transition-colors duration-150 hover:text-foreground aria-[current=page]:border-foreground aria-[current=page]:text-foreground max-desk:pt-3"
        >
          {VIEW_TITLES[each]}
        </Link>
      ))}
    </nav>
  );
}
