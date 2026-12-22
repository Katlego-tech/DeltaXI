import type { Metadata } from "next";
import { LeagueScreen } from "@/components/leagues/league-screen";
import { firstOf, VIEW_TITLES, type View } from "@/lib/href";

type Props = PageProps<"/leagues/[id]">;

const viewOf = async ({ searchParams }: Pick<Props, "searchParams">): Promise<View> =>
  (await searchParams).view === "threat" ? "threat" : "radar";

export async function generateMetadata(props: Props): Promise<Metadata> {
  return { title: VIEW_TITLES[await viewOf(props)] };
}

export default async function LeaguePage(props: Props) {
  const { id } = await props.params;
  const gw = firstOf((await props.searchParams).gw);
  // Another league or gameweek starts afresh; the other view of the same one does not.
  return <LeagueScreen key={`${id} ${gw}`} id={id} gw={gw} view={await viewOf(props)} />;
}
