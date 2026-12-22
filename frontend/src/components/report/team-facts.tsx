import type { ReactNode } from "react";
import { Skeleton } from "@/components/shared/skeleton";
import type { ChipName, SquadFacts } from "@/lib/api";
import { integer, money } from "@/lib/format";
import { Section } from "@/components/shared/section";

const CHIPS: Record<ChipName, string> = {
  wildcard: "Wildcard",
  freehit: "Free hit",
  bboost: "Bench boost",
  "3xc": "Triple captain",
};

/** Bank, value, rank and chips; bars in their places until the facts are there. */
export function TeamFacts({ facts }: { facts?: SquadFacts }) {
  return (
    <Section title="Your team">
      <dl>
        <Row label="In the bank" at="bank" value={facts && money(facts.bank)} />
        <Row label="Team value" note="bank included" at="squad_value" value={facts && money(facts.squad_value)} />
        <Row label="Overall rank" at="overall_rank" value={facts && integer(facts.overall_rank)} />
        <Row label="Chips left" at="chips_available" value={facts && chips(facts.chips_available)} />
      </dl>
    </Section>
  );
}

const chips = (left: ChipName[]) =>
  left.length === 0 ? (
    "None"
  ) : (
    <ul>
      {left.map((chip) => (
        <li key={chip}>{CHIPS[chip]}</li>
      ))}
    </ul>
  );

interface RowProps {
  label: string;
  note?: string;
  at: string;
  value: ReactNode | undefined;
}

function Row({ label, note, at, value }: RowProps) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-[5px]">
      <dt className="text-muted-foreground">
        {label}
        {note && <span className="text-small"> {note}</span>}
      </dt>
      <dd className="text-right font-semibold">
        {value === undefined ? <Skeleton className="w-16" /> : <div data-fact={`/squad/${at}`}>{value}</div>}
      </dd>
    </div>
  );
}
