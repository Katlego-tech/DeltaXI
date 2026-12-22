import { PriceChange } from "@/components/shared/price-change";
import type { HoldingFacts, PlayerFacts } from "@/lib/api";
import { money } from "@/lib/format";
import { Cell } from "@/components/shared/cell";

const PLACE = "order-5 col-span-3";

export function PriceCells({ player, holding }: { player: PlayerFacts; holding: HoldingFacts }) {
  const bought = `/squad/holdings/${holding.element_id}`;
  const now = `/squad/players/${player.element_id}`;
  const { purchase_source: source, purchase_gameweek: gameweek } = holding;
  return (
    <>
      <Cell label="Bought" className={PLACE}>
        <Price tenths={holding.purchase_cost} at={`${bought}/purchase_cost`} />
        {source !== "unknown" && (
          <span
            data-fact={`${bought}/purchase_source`}
            className="block text-[11px] leading-[13px] text-muted-foreground"
          >
            GW<span data-fact={`${bought}/purchase_gameweek`}>{gameweek}</span>{" "}
            {source === "transfer" ? "transfer" : "start price"}
          </span>
        )}
      </Cell>
      <Cell label="Now" className={PLACE}>
        <Price tenths={player.now_cost} at={`${now}/now_cost`} />
      </Cell>
      <Cell label="This GW" className={PLACE}>
        <PriceChange tenths={player.cost_change_event} at={`${now}/cost_change_event`} />
      </Cell>
      <Cell label="Sells, by DeltaXI" className={PLACE}>
        <Price tenths={holding.sell_cost} at={`${bought}/sell_cost`} />
      </Cell>
    </>
  );
}

/** FPL gives no purchase price for a squad entered after gameweek 1, so none is shown. */
const Price = ({ tenths, at }: { tenths: number | null; at: string }) =>
  tenths === null ? (
    <span data-fact={at} className="inline-block max-w-[70px] text-small leading-[14px] text-muted-foreground">
      not published by FPL
    </span>
  ) : (
    <span data-fact={at} className="font-semibold">
      {money(tenths)}
    </span>
  );
