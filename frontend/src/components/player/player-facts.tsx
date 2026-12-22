import type { ReactNode } from "react";
import { PriceChange } from "@/components/shared/price-change";
import { Section } from "@/components/shared/section";
import { Skeleton } from "@/components/shared/skeleton";
import { StatusPill } from "@/components/shared/status-pill";
import type { PlayerProfile } from "@/lib/api";
import { integer, money, percent, signedInteger } from "@/lib/format";

const ROWS: [string, (player: PlayerProfile) => ReactNode][] = [
  ["Availability", (player) => <Availability {...player} />],
  ["Chance of playing next round", ({ chance_of_playing_next_round: chance }) => (chance === null ? "No news from FPL" : `${chance}%`)],
  ["Form", ({ form }) => form],
  ["Expected points next round, by FPL", ({ ep_next }) => ep_next ?? <span className="text-muted-foreground">–</span>],
  ["Owned by", ({ selected_by_percent }) => percent(selected_by_percent)],
  ["Price now", ({ now_cost }) => money(now_cost)],
  ["Price change this gameweek", ({ cost_change_event }) => <PriceChange tenths={cost_change_event} at="/player/cost_change_event" />],
  ["Transfers in this gameweek", ({ transfers_in_event }) => integer(transfers_in_event)],
  ["Transfers out this gameweek", ({ transfers_out_event }) => integer(transfers_out_event)],
  ["Net transfers", ({ net_transfers_event }) => signedInteger(net_transfers_event)],
];

/** FPL's own figures for the player; bars in their places until they are there. */
export const PlayerFactsList = ({ player }: { player?: PlayerProfile }) => (
  <Section title="Form and price">
    <dl aria-busy={!player} className="pt-1">
      {ROWS.map(([label, show]) => (
        <div key={label} className="flex items-baseline justify-between gap-3 py-[5px]">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="text-right font-semibold">{player ? show(player) : <Skeleton className="w-14" />}</dd>
        </div>
      ))}
    </dl>
  </Section>
);

const Availability = ({ news, ...player }: PlayerProfile) => (
  <>
    <StatusPill {...player} at="/player" />
    {news && <span className="mt-1 block font-normal"> {news}</span>}
  </>
);
