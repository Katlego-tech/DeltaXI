import Link from "next/link";
import { OutcomePill } from "@/components/shared/outcome-pill";
import type { LeagueRef, PartialLeague, StrategyListItem as Item } from "@/lib/api";
import { strategyHref } from "@/lib/href";
import { leagueName, withLeagueNames } from "@/lib/words";

/** Name and pill, the verdict, the arrow; on a phone the verdict goes below. */
export const ITEM =
  "relative grid grid-cols-[minmax(0,1fr)_24px] items-start gap-x-3 gap-y-2.5 border-t border-rule pt-[18px] pb-5 first:border-t-0 first:pt-1 desk:grid-cols-[208px_minmax(0,1fr)_24px] desk:gap-6";
const TITLE = "text-[17px] leading-[22px] font-[650] [font-stretch:106%]";

export function StrategyListItem({ item, leagues }: { item: Item; leagues: LeagueRef[] }) {
  const { strategy_id, league_id, title, league_name, available, unavailable_reason, verdict, partial } = item;
  const name = (
    <>
      {title}
      {league_name && (
        <>
          {" "}
          <span className="block text-body font-normal text-muted-foreground [font-stretch:100%]">{league_name}</span>
        </>
      )}
    </>
  );
  if (!available || !verdict) {
    return (
      <li className={ITEM}>
        <h2 className={TITLE}>{name}</h2>{" "}
        <div className="max-desk:order-last max-desk:col-span-full">
          <p className="text-reading">Not worked out this time</p>{" "}
          <p className="mt-0.5 text-small text-muted-foreground">{unavailable_reason}</p>
        </div>
      </li>
    );
  }
  return (
    <li className={ITEM}>
      <div className="max-desk:flex max-desk:flex-wrap max-desk:items-baseline max-desk:justify-between max-desk:gap-x-3 max-desk:gap-y-1.5">
        <h2 className={TITLE}>
          {/* The whole row can be pressed. */}
          <Link
            href={strategyHref(strategy_id, league_id)}
            className="underline-offset-[3px] after:absolute after:inset-0 hover:underline"
          >
            {name}
          </Link>
        </h2>{" "}
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 desk:mt-[7px]">
          <OutcomePill outcome={verdict.outcome} />
          {partial?.leagues.map((league) => (
            <span key={league.league_id} className="narrow text-small text-notice">
              {coverage(league, league_id, leagues)}
            </span>
          ))}
        </div>
      </div>{" "}
      <p className="max-w-[76ch] text-reading max-desk:order-last max-desk:col-span-full">{withLeagueNames(verdict.summary, leagues)}</p>
      <svg
        width="7"
        height="12"
        viewBox="0 0 7 12"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        aria-hidden="true"
        className="mt-[7px] justify-self-end text-muted-foreground"
      >
        <path d="m1 1 5 5-5 5" />
      </svg>
    </li>
  );
}

/** A row about one league already names it; the others may read several. */
function coverage({ league_id, n_entries, expected_entries }: PartialLeague, own: number | null, leagues: LeagueRef[]) {
  const words = `${n_entries} of ${expected_entries} entries`;
  if (league_id === own) return words;
  return `${leagueName(leagues, league_id)}: ${words}`;
}
