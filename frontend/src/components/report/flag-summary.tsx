"use client";

import { Fragment, useRef, useState } from "react";
import { Skeleton } from "@/components/shared/skeleton";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { Flag, FlagKind, ReportCounts, SquadFacts } from "@/lib/api";
import { rowId } from "./squad-row";
import { Section } from "@/components/shared/section";

const KINDS: [FlagKind, string][] = [
  ["injured", "Injured"],
  ["suspended", "Suspended"],
  ["unavailable", "Unavailable"],
  ["doubtful", "Doubtful"],
  ["blank", "Blank"],
  ["tough_run", "Tough run"],
];

export function FlagSummary({ facts, counts }: { facts: SquadFacts; counts: ReportCounts }) {
  const { flags_total: total, flags_by_kind } = counts;
  if (total === 0) {
    return (
      <Section title={<span data-fact="/counts/flags_total">No flags</span>}>
        <p className="text-muted-foreground">Everyone is available and nobody has a tough run.</p>
      </Section>
    );
  }
  const flags = facts.flags.map((flag, index) => ({ flag, at: `/squad/flags/${index}` }));
  return (
    <Section
      title={
        <>
          <span data-fact="/counts/flags_total">{total}</span> {total === 1 ? "flag" : "flags"}
        </>
      }
    >
      <dl>
        {KINDS.filter(([kind]) => flags_by_kind[kind] > 0).map(([kind, words]) => (
          <div key={kind} className="grid grid-cols-[104px_minmax(0,1fr)] items-baseline gap-3 py-[5px]">
            <dt className="font-semibold">
              <span data-fact={`/counts/flags_by_kind/${kind}`} className="inline-block min-w-3 text-right font-bold">
                {flags_by_kind[kind]}
              </span>{" "}
              <span className="ml-[5px]">{words}</span>
            </dt>
            <dd>
              {flags
                .filter(({ flag }) => flag.kind === kind)
                .map(({ flag, at }, i, all) => (
                  <Fragment key={at}>
                    <span className="whitespace-nowrap">
                      <FlaggedPlayer
                        flag={flag}
                        at={at}
                        name={facts.players[flag.element_id]?.web_name ?? `Player ${flag.element_id}`}
                      />
                      {i < all.length - 1 && ","}
                    </span>{" "}
                  </Fragment>
                ))}
            </dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

function FlaggedPlayer({ flag, at, name }: { flag: Flag; at: string; name: string }) {
  const [open, setOpen] = useState(false);
  const leaving = useRef(false);
  const target = rowId(flag.element_id);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <span data-fact={at}>
        <PopoverTrigger className="text-left underline decoration-input underline-offset-[3px] hover:decoration-current">
          {name}
        </PopoverTrigger>
      </span>
      <PopoverContent
        align="start"
        aria-label={`Why ${name} is flagged`}
        onCloseAutoFocus={(event) => {
          if (!leaving.current) return;
          leaving.current = false;
          event.preventDefault();
          document.getElementById(target)?.focus({ preventScroll: true });
        }}
      >
        <p>{flag.reason}</p>
        <a
          href={`#${target}`}
          onClick={() => {
            leaving.current = true;
            setOpen(false);
          }}
          className="mt-2 inline-block underline decoration-input underline-offset-[3px] hover:decoration-current"
        >
          See {name} in your squad
        </a>
      </PopoverContent>
    </Popover>
  );
}

export const FlagSummarySkeleton = () => (
  <Section title="Flags">
    {["w-1/2", "w-2/5", "w-3/5"].map((width) => (
      <div key={width} className="grid h-[31px] grid-cols-[104px_minmax(0,1fr)] items-center gap-3">
        <Skeleton className="w-20" />
        <Skeleton className={width} />
      </div>
    ))}
  </Section>
);
