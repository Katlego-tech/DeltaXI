import { useMe } from "./use-me";

/** Under the head of a league screen: the league of a gameweek is about the squads that played in it. */
export function FreeHitNote({ gameweek }: { gameweek: number }) {
  const me = useMe();
  if (me?.entry.active_chip !== "freehit" || me.gameweek !== gameweek) return null;
  return (
    <p className="mt-1 text-muted-foreground">
      {`Your squad here is your GW${gameweek} Free Hit squad. FPL has since given back your earlier squad; the report and the strategies use that one.`}
    </p>
  );
}
