import { FixtureTerrain, TERRAIN } from "@/components/shared/fixture-terrain";
import { Figure, Figures } from "@/components/shared/figures";
import { Section } from "@/components/shared/section";
import type { PlayerFacts, PlayerResponse } from "@/lib/api";
import { zoneOf } from "@/lib/format";

/** The five gameweeks ahead. Only a report has them, and a report covers only my own players. */
export function PlayerFixtures({ response }: { response?: PlayerResponse }) {
  return <Section title="Next five fixtures">{response ? <Content {...response} /> : <Placeholder />}</Section>;
}

function Content({ in_my_squad, squad_facts }: PlayerResponse) {
  // Decided by `in_my_squad`: the facts can also be missing for a player who is mine.
  if (!in_my_squad) return <Notice>Fixtures are only worked out for players in your squad.</Notice>;
  if (!squad_facts) return <Notice>The fixture run for this squad has not been worked out yet.</Notice>;
  return (
    <>
      <Explanation {...squad_facts} />
      <FixtureTerrain player={squad_facts} />
      <Figures className="mt-5 grid-cols-3">
        <Average label="Next 3 average" value={squad_facts.next3_avg_fdr} />
        <Average label="Next 5 average" value={squad_facts.next5_avg_fdr} />
        <Average label="Previous 5 average" value={squad_facts.prev5_avg_fdr} />
      </Figures>
    </>
  );
}

const Notice = ({ children }: { children: string }) => (
  <p className="rounded-control border border-dashed border-input px-4 py-3.5">{children}</p>
);

/** The kick-offs stand without their zone, so it is named here. It can change with the clocks. */
function Explanation({ fixtures }: Pick<PlayerFacts, "fixtures">) {
  const zones = new Set(fixtures.flatMap(({ kickoff_time }) => (kickoff_time === null ? [] : [zoneOf(kickoff_time)])));
  return (
    <p className="-mt-2 mb-3.5 text-muted-foreground">
      FPL’s difficulty rating (FDR), 1 to 5.
      {zones.size > 0 && ` Kick-off times in ${[...zones].join(" and ")}.`}
    </p>
  );
}

const Average = ({ label, value }: { label: string; value: string | null }) => (
  <Figure label={label} className={value === null ? "text-muted-foreground" : undefined}>
    {value ?? "–"}
  </Figure>
);

const Placeholder = () => (
  <div aria-busy="true" className={`${TERRAIN} pt-[70px]`}>
    {[0, 1, 2, 3, 4].map((i) => (
      <span key={i} data-placeholder="" className="h-[calc(3*var(--step))] bg-secondary" />
    ))}
  </div>
);
