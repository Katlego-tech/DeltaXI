import { LINE } from "./shared-links";

const MEANINGS = [
  ["same", "Same multiplier"],
  ["mine", "Yours counts for more"],
  ["against", "Theirs counts for more"],
] as const;

/** What the lines say. A phone has no lines, so it has no key either. */
export const LinkKey = () => (
  <ul className="mt-4 flex gap-6 text-small text-muted-foreground max-desk:hidden">
    {MEANINGS.map(([line, words]) => (
      <li key={line} className="flex items-center gap-[7px]">
        <svg width="26" height="3" viewBox="0 0 26 3" aria-hidden="true">
          <path d="M0 1.5h26" className={LINE[line]} />
        </svg>
        {words}
      </li>
    ))}
  </ul>
);
