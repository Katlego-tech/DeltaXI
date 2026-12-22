import Link from "next/link";
import type { PlayerLabel } from "@/lib/api";
import { playerHref, type Origin } from "@/lib/href";
import { cn } from "@/lib/utils";
import { ROW_LINK } from "./cell";

interface PlayerLinkProps {
  player: Pick<PlayerLabel, "web_name"> & { element_id: number };
  /** The screen this link stands on, which the player's screen leads back to. */
  from: Origin;
  className?: string;
}

/** A player's name, wherever it stands for the player: it opens the player's own screen. */
export const PlayerLink = ({ player, from, className }: PlayerLinkProps) => (
  <Link href={playerHref(player.element_id, from)} className={cn(ROW_LINK, className)}>
    {player.web_name}
  </Link>
);
