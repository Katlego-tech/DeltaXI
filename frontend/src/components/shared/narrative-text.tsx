"use client";

import { useEffect, useState } from "react";
import type { NarrativeCommon, NarrativeSentence } from "@/lib/api";
import { describeFact, elementsShowing, resolves, type FactDocuments } from "@/lib/facts";
import { timestamp } from "@/lib/format";
import { cn } from "@/lib/utils";
import { withLeagueNames, type NamedLeagues } from "@/lib/words";

interface NarrativeTextProps {
  sentences: NarrativeSentence[];
  /** What the sentences' fact references point into. */
  documents: FactDocuments;
  /** For sentences that can give a league by its ID. */
  leagues?: NamedLeagues;
  /** False where the heading already says that the text is general. */
  tagGeneral?: boolean;
}

/** Where a cited value is on the screen. A pointer to nothing is nowhere, whatever stands around it. */
const placesOf = (pointer: string, documents: FactDocuments) =>
  resolves(pointer, documents) ? elementsShowing(pointer) : [];

/** Claude's sentences as plain text. Pressing a sentence's button marks the facts it cites. */
export function NarrativeText({ sentences, documents, leagues, tagGeneral = true }: NarrativeTextProps) {
  const [open, setOpen] = useState<{ text: string; elsewhere: string[] } | null>(null);
  const refs = sentences.find(({ text }) => text === open?.text)?.fact_refs;

  useEffect(() => {
    const marked = refs?.flatMap((pointer) => placesOf(pointer, documents)) ?? [];
    marked.forEach((element) => element.setAttribute("data-cited", ""));
    return () => marked.forEach((element) => element.removeAttribute("data-cited"));
  }, [refs, documents]);

  function show({ text, fact_refs }: NarrativeSentence) {
    const elements = fact_refs.flatMap((pointer) => placesOf(pointer, documents));
    // The phone and the wide table hide some of them.
    const first = elements.find((element) => element.getClientRects().length) ?? elements[0];
    first?.scrollIntoView({ block: "nearest", inline: "nearest" });
    setOpen({ text, elsewhere: fact_refs.filter((pointer) => !placesOf(pointer, documents).length) });
  }

  return (
    <ul className="max-w-[660px] space-y-2.5 text-reading">
      {sentences.map((sentence) => {
        const { text, kind, fact_refs } = sentence;
        const isOpen = open?.text === text;
        const count = fact_refs.length;
        return (
          <li key={text} className={cn(tagGeneral && kind === "general" && "text-muted-foreground")}>
            <span>{withLeagueNames(text, leagues)}</span>{" "}
            {kind === "general" ? (
              tagGeneral && <span className="text-small">General advice</span>
            ) : (
              <button
                type="button"
                onClick={() => (isOpen ? setOpen(null) : show(sentence))}
                className="narrow text-[13px] font-[550] whitespace-nowrap text-mine underline decoration-mine/40 underline-offset-[3px] hover:decoration-current"
              >
                {isOpen ? "Hide facts" : `Show ${count} ${count === 1 ? "fact" : "facts"}`}
              </button>
            )}
            {isOpen && open.elsewhere.length > 0 && (
              <ul className="mt-1 text-small text-muted-foreground">
                {open.elsewhere.map((pointer) => (
                  <li key={pointer}>{describeFact(pointer, documents)}</li>
                ))}
              </ul>
            )}
          </li>
        );
      })}
    </ul>
  );
}

type WrittenByProps = Pick<NarrativeCommon, "model" | "generated_at" | "carried_from_generated_at">;

export function WrittenBy({ model, generated_at, carried_from_generated_at: written }: WrittenByProps) {
  if (!model || !generated_at) return null;
  return (
    <p className="mt-3 text-small text-muted-foreground">
      Written by Claude ({model}){" "}
      {written
        ? `${timestamp(written)}, still true at ${timestamp(generated_at)}`
        : `from the facts on this page, ${timestamp(generated_at)}`}
    </p>
  );
}
