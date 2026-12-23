import type { RivalFreeHits } from "@/lib/api";

/** Which squads a league's figures count for the rivals who played Free Hit. */
export function rivalFreeHitsText({ gameweek, earlier_squads: back, free_hit_squads: kept }: RivalFreeHits) {
  const rivals = back + kept;
  const counted =
    kept === 0
      ? "counted with the squad FPL has given back"
      : back === 0
        ? "their earlier squad is not stored, so the Free Hit squad is counted"
        : `${back} counted with the squad FPL has given back, ${kept} with the Free Hit squad (earlier squad not stored)`;
  return `${rivals} ${rivals === 1 ? "rival" : "rivals"} played Free Hit in GW${gameweek}: ${counted}`;
}

interface RivalFreeHitsNoteProps {
  told: RivalFreeHits | null;
  /** The pointer of the league's facts. */
  at: string;
  /** The league's name, where the note does not stand under it. */
  league?: string;
}

export function RivalFreeHitsNote({ told, at, league }: RivalFreeHitsNoteProps) {
  if (!told) return null;
  const pointers = ["chip", "gameweek", "earlier_squads", "free_hit_squads"].map((field) => `${at}/rival_free_hits/${field}`);
  return (
    <p data-fact={pointers.join(" ")} className="mt-1 text-muted-foreground">
      {league ? `${league}: ${rivalFreeHitsText(told)}` : rivalFreeHitsText(told)}
    </p>
  );
}
