import type { Metadata } from "next";
import { SquadComparison } from "@/components/squad/squad-comparison";
import { firstOf } from "@/lib/href";

export const metadata: Metadata = { title: "Squad comparison" };

export default async function SquadPage({ params, searchParams }: PageProps<"/leagues/[id]/entries/[entryId]">) {
  const { id, entryId } = await params;
  const gw = firstOf((await searchParams).gw);
  return <SquadComparison key={`${id} ${entryId} ${gw}`} id={id} entryId={entryId} gw={gw} />;
}
