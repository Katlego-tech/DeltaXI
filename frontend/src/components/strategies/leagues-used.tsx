import Link from "next/link";
import { TEXT_LINK } from "@/components/shared/cell";
import { Section } from "@/components/shared/section";
import type { LeagueRef } from "@/lib/api";
import { leagueHref } from "@/lib/href";
import { cn } from "@/lib/utils";

interface LeaguesUsedProps {
  leagues: LeagueRef[];
  /** The gameweek of the squad and of the leagues' picks. */
  gameweek: number;
  stale: boolean;
}

/** Which private leagues the strategies could read, and why not the others. */
export function LeaguesUsed({ leagues, gameweek, stale }: LeaguesUsedProps) {
  // An eligible league can still be waiting for its first data.
  const analysed = leagues.filter((league) => league.analysed).length;
  // Last good data can be of an earlier gameweek than the one a league opens on by itself.
  const gw = stale ? String(gameweek) : null;
  return (
    <Section title="Leagues used">
      <p className="text-muted-foreground">
        {analysed === 0
          ? "No private league has been analysed yet, so league tactics cannot run."
          : `${analysed} private ${analysed === 1 ? "league" : "leagues"} analysed`}
      </p>
      {leagues.length > 0 && (
        <ul className="mt-[18px] space-y-3.5">
          {leagues.map((league) => (
            <li key={league.league_id}>
              {league.analysed ? (
                <Link href={leagueHref(String(league.league_id), { gw })} className={cn("font-semibold", TEXT_LINK)}>
                  {league.name}
                </Link>
              ) : (
                <>
                  <b className="font-semibold">{league.name}</b>{" "}
                  <span className="block text-muted-foreground">
                    {league.skip_reason ?? `Not analysed for GW${gameweek} yet`}
                  </span>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-[18px]">
        <Link href="/leagues" className={TEXT_LINK}>
          See all your leagues
        </Link>
      </p>
    </Section>
  );
}
