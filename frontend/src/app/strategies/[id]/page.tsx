import type { Metadata } from "next";
import { StrategyScreen } from "@/components/strategies/strategy-screen";
import { firstOf } from "@/lib/href";
import { isStrategy, STRATEGIES } from "@/lib/words";

type Props = PageProps<"/strategies/[id]">;

export async function generateMetadata({ params }: Pick<Props, "params">): Promise<Metadata> {
  const { id } = await params;
  return { title: isStrategy(id) ? STRATEGIES[id] : "Strategy" };
}

export default async function StrategyPage({ params, searchParams }: Props) {
  const { id } = await params;
  const leagueId = firstOf((await searchParams).league_id);
  return <StrategyScreen key={`${id} ${leagueId}`} id={id} leagueId={leagueId} />;
}
