import type { ReactNode } from "react";
import type { LeagueRef, PartialInfo, PartialLeague, StaleInfo } from "@/lib/api";
import { age, timestamp } from "@/lib/format";

interface DataBannersProps {
  stale: StaleInfo | null;
  partial: PartialInfo | null;
  /** The gameweek the shown data belongs to. */
  gameweek: number | null;
  /** The leagues the response names; any other is shown as "League {id}". */
  leagues?: Pick<LeagueRef, "league_id" | "name">[];
}

/** The objects decide, not `status`: both can be set, and then both show, stale first. */
export function DataBanners({ stale, partial, gameweek, leagues }: DataBannersProps) {
  if (!stale && !partial?.leagues.length) return null;
  const nameOf = (id: number) => leagues?.find(({ league_id }) => league_id === id)?.name ?? `League ${id}`;
  return (
    <ul className="mb-4 space-y-2">
      {stale && <Banner>{staleText(stale, gameweek)}</Banner>}
      {partial?.leagues.map((league) => (
        <Banner key={league.league_id}>
          <b className="font-[650]">{nameOf(league.league_id)} is incomplete.</b> {partialText(league)}
        </Banner>
      ))}
    </ul>
  );
}

function staleText({ reason, since, age_seconds, last_error }: StaleInfo, gameweek: number | null) {
  const from = timestamp(since);
  const old = age(age_seconds);
  switch (reason) {
    case "upstream_down":
      return (
        <>
          <b className="font-[650]">FPL cannot be reached.</b> You are looking at the last good data, from {from}, {old}{" "}
          old.
        </>
      );
    case "refresh_failed":
      return (
        <>
          <b className="font-[650]">The last refresh failed.</b> You are looking at data from {from}, {old} old.
          {last_error && (
            <details>
              <summary className="cursor-pointer underline underline-offset-[3px]">Details</summary>
              {last_error}
            </details>
          )}
        </>
      );
    case "awaiting_ingest":
      return (
        <>
          <b className="font-[650]">The new gameweek has not been loaded yet.</b> This is still GW{gameweek}, from {from}.
        </>
      );
    case "refresh_overdue":
      return (
        <>
          <b className="font-[650]">This data has not been refreshed for over a day.</b> It is from {from}.
        </>
      );
  }
}

const partialText = ({ n_entries, expected_entries, missing_count, missing_entry_ids }: PartialLeague) =>
  `Computed over ${n_entries} of ${expected_entries} entries. ${missing_count} ${
    missing_count === 1 ? "entry is" : "entries are"
  } missing: ${missing_entry_ids.join(", ")}.`;

function Banner({ children }: { children: ReactNode }) {
  return (
    <li className="flex items-start gap-3 rounded-control bg-notice-soft px-3.5 py-[11px] text-notice">
      <svg
        width="16"
        height="16"
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        aria-hidden="true"
        className="mt-0.5 shrink-0"
      >
        <circle cx="8" cy="8" r="6.6" />
        <path d="M8 4.4v4.2M8 11.2v.2" />
      </svg>
      <div>{children}</div>
    </li>
  );
}
