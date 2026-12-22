import Link from "next/link";
import { useId } from "react";
import { TEXT_LINK } from "@/components/shared/cell";
import { Figure, Figures } from "@/components/shared/figures";
import type { PlayerLeagueView } from "@/lib/api";
import { hundredths } from "@/lib/decimal";
import { multiplier, netExposure, percent, timestamp } from "@/lib/format";
import { leagueHref } from "@/lib/href";
import { OwnersTable } from "./owners-table";

interface PlayerLeagueProps {
  view: PlayerLeagueView;
  /** The gameweek the links must name, if any. */
  gw: string | null;
}

/** What the player is worth in one league, and the entries that have them. */
export function PlayerLeague({ view, gw }: PlayerLeagueProps) {
  const id = useId();
  const { league, asset, owners, n_entries, expected_entries } = view;
  const leagueId = String(league.league_id);
  return (
    <section aria-labelledby={id}>
      <h3 id={id} className="role-section break-words">
        <Link href={leagueHref(leagueId, { gw })} className={TEXT_LINK}>
          {league.name}
        </Link>
      </h3>
      <p className="mt-0.5 mb-[18px] text-muted-foreground">
        GW{view.gameweek}, computed over {n_entries} of {expected_entries} entries, {timestamp(view.computed_at)}
      </p>
      {asset ? (
        <>
          <Figures className="mb-[26px] max-w-[860px] grid-cols-2 desk:grid-cols-5">
            <Figure label="Owned by">
              {asset.owners_count} of {n_entries}
            </Figure>
            <Figure label="ML-Own">{percent(asset.ml_own_pct)}</Figure>
            <Figure label="ML-EO">{percent(asset.ml_eo_pct)}</Figure>
            <Figure label="Your multiplier">{multiplier(asset.my_multiplier)}</Figure>
            <Figure label="Net exposure, pp" className={sideOf(asset.net_exposure_pp)}>
              {netExposure(asset.net_exposure_pp)}
            </Figure>
          </Figures>
          <OwnersTable owners={owners} leagueId={leagueId} gw={gw} />
        </>
      ) : (
        <p>
          Nobody in {league.name} owns this player{view.metrics_status === "partial" && ", among the entries we have"}.
        </p>
      )}
    </section>
  );
}

/** For me or against me; the sign says it too. */
function sideOf(exposure: string) {
  const points = hundredths(exposure);
  return points > 0 ? "text-mine" : points < 0 ? "text-against" : undefined;
}
