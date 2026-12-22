import type { Metadata } from "next";
import { PlayerScreen } from "@/components/player/player-screen";
import { firstOf, originOf } from "@/lib/href";

export const metadata: Metadata = { title: "Player" };

export default async function PlayerPage({ params, searchParams }: PageProps<"/players/[elementId]">) {
  const { elementId } = await params;
  const query = await searchParams;
  return <PlayerScreen key={elementId} elementId={elementId} from={originOf((name) => firstOf(query[name]))} />;
}
