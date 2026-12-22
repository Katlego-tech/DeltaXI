import type { ComparedPick, RivalSquadResponse } from "@/lib/api";
import { FIRST_BENCH_SLOT } from "@/lib/squad";
import { ROWS } from "./squad-column";

/** Whose multiplier is higher. */
type Line = "same" | "mine" | "against";

export const LINE: Record<Line, string> = {
  same: "stroke-neutral-mark [stroke-width:1.25px]",
  mine: "stroke-mine [stroke-width:3px]",
  against: "stroke-against [stroke-width:3px]",
};

/** The middle of a slot's row, counted in rows: each group has a heading above it. */
const middleOf = ({ squad_slot }: ComparedPick) => squad_slot + (squad_slot < FIRST_BENCH_SLOT ? 0.5 : 1.5);

const between = (mine: ComparedPick, theirs: ComparedPick): Line =>
  mine.multiplier === theirs.multiplier ? "same" : mine.multiplier > theirs.multiplier ? "mine" : "against";

/**
 * Joins the two rows of each shared player. The rows of both squads are all equally high, so the
 * picture is drawn in rows and stretched to the squads' height: nothing has to be measured. The
 * rows say the same in words.
 */
export function SharedLinks({ my_picks, rival_picks, shared_element_ids }: RivalSquadResponse) {
  const links = shared_element_ids.flatMap((id) => {
    const [mine, theirs] = [my_picks, rival_picks].map((picks) => picks.find(({ element_id }) => element_id === id));
    return mine && theirs ? [{ id, line: between(mine, theirs), from: middleOf(mine), to: middleOf(theirs) }] : [];
  });
  // The coloured lines lie over the thin ones.
  const ordered = [...links.filter(({ line }) => line === "same"), ...links.filter(({ line }) => line !== "same")];
  return (
    <svg
      aria-hidden="true"
      viewBox={`0 0 100 ${ROWS}`}
      preserveAspectRatio="none"
      fill="none"
      className="absolute inset-y-0 left-3 h-full w-[calc(100%-24px)] overflow-visible"
    >
      {ordered.map(({ id, line, from, to }) => (
        <path
          key={id}
          data-element={id}
          data-line={line}
          d={`M0 ${from}C40 ${from} 60 ${to} 100 ${to}`}
          vectorEffect="non-scaling-stroke"
          className={LINE[line]}
        />
      ))}
    </svg>
  );
}
