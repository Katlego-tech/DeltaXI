import Link from "next/link";
import { Button } from "@/components/ui/button";
import { ApiError, type ErrorCode } from "@/lib/api";
import { dayTime } from "@/lib/format";
import { leagueHref } from "@/lib/href";

interface Explanation {
  title: string;
  body?: string;
  link?: { href: string; label: string };
  retry?: boolean;
}

const TO_REPORT = { href: "/", label: "Go to the report" };
const TO_STRATEGIES = { href: "/strategies", label: "See the strategies" };
const TO_LEAGUES = { href: "/leagues", label: "See your leagues" };

export const INVALID_ADDRESS = { title: "This address is not valid", link: TO_REPORT } satisfies Explanation;

const LOAD_FAILED: Explanation = { title: "DeltaXI could not load this page", retry: true };

/** What the page that failed was going to show. */
type Subject = "report" | "strategies" | "leagues" | "player";

const APPEARS: Record<Subject, string> = {
  report: "The report appears",
  strategies: "The strategies appear",
  leagues: "Your leagues appear",
  player: "The player appears",
};

const BEING_BUILT: Record<Subject, string> = {
  report: "Your report is being built",
  strategies: "Your strategies are being built",
  leagues: "Your leagues are being built",
  player: "The player’s data is being built",
};

function explain(error: Error, subject: Subject, gw: string | null): Explanation {
  if (!(error instanceof ApiError)) return LOAD_FAILED;
  const { code, details } = error;
  const toLeague = { href: leagueHref(String(details.league_id), { gw }), label: "Go to the league" };
  switch (code as ErrorCode) {
    case "no_squad_yet":
      return { title: "No squad to show yet", body: noSquadReason(details, subject) };
    case "season_complete":
      return { title: "The season is over", body: "There is no next gameweek to report on.", link: TO_LEAGUES };
    case "no_report":
      return {
        title: `No report was stored for gameweek ${details.gameweek}`,
        link: { href: "/", label: "See the current report" },
      };
    case "strategy_not_found":
      return { title: "There is no such strategy", link: TO_STRATEGIES };
    case "league_not_found":
      return { title: "You are not in a league with this ID", link: TO_LEAGUES };
    case "league_skipped":
      return { title: String(details.skip_reason), link: TO_LEAGUES };
    case "no_league_data":
      return {
        title: `No data for this league in gameweek ${details.gameweek}`,
        body: "It appears after the deadline refresh.",
        link: TO_LEAGUES,
      };
    case "my_picks_missing":
      return {
        title: `Your own picks for gameweek ${details.gameweek} are missing`,
        body: "Without them your exposure cannot be worked out.",
        link: TO_LEAGUES,
      };
    case "entry_not_in_league":
      return {
        title: "That entry is not in this league",
        link: toLeague,
      };
    case "player_not_found":
      return { title: "FPL has no player with this ID", link: TO_REPORT };
    case "comparison_target_missing_picks":
      return {
        title: `Entry ${details.entry_id}’s picks were not stored for gameweek ${details.gameweek}`,
        body: "There is nothing to compare.",
        link: toLeague,
      };
    case "no_comparison_target":
      return { title: "You are the only entry in this league" };
    case "data_not_ready": {
      const again = error.retryAfter ? `This page tries again in ${error.retryAfter} seconds.` : undefined;
      if (details.reason === "squad_not_restored") return squadNotRestored(details, again);
      return { title: BEING_BUILT[subject], body: again };
    }
    case "data_incomplete":
      if (subject === "player") {
        return {
          title: "This player’s data is not stored yet",
          body: `Missing: ${details.missing}. It appears after the next refresh. Until then nothing from another gameweek is shown in its place.`,
          retry: true,
        };
      }
      return {
        title: "FPL data is missing a piece",
        body: `Missing: ${details.missing}. It is rebuilt at the next refresh.`,
        retry: true,
      };
    case "validation_error":
      return INVALID_ADDRESS;
    // The API not knowing a route is a fault between the two programs, not in the reader's address.
    case "not_found":
    case "method_not_allowed":
    case "db_unavailable":
    case "internal_error":
    default:
      return LOAD_FAILED;
  }
}

function noSquadReason({ reason, next_deadline_time: deadline }: Record<string, unknown>, subject: Subject) {
  switch (reason) {
    case "season_not_started":
      return typeof deadline === "string"
        ? `The season’s first deadline has not passed. It is ${dayTime(deadline)}.`
        : "The season’s first deadline has not passed.";
    case "entry_not_found":
      return "FPL has no entry with this ID. Check DELTAXI_ENTRY_ID.";
    default:
      return `Your entry has not been loaded from FPL. ${APPEARS[subject]} here after the next refresh.`;
  }
}

function squadNotRestored({ squad_from_gameweek, last_error }: Record<string, unknown>, again = ""): Explanation {
  const squad = `GW${squad_from_gameweek} squad`;
  // The error is shown as sent, which may be without a full stop, so what follows it takes a new line.
  const why = last_error ? `The last attempt to fetch it failed: ${last_error}\n` : "It has not been fetched yet. ";
  return {
    title: `Waiting for your ${squad}`,
    body: `You played Free Hit, so FPL has given your ${squad} back to you. ${why}${again}`.trimEnd(),
  };
}

interface ErrorStateProps {
  error: Error;
  subject?: Subject;
  /** The gameweek of the address, for links that stay inside a league. */
  gw?: string | null;
  onRetry?: () => void;
  /** True while the page is being asked for again. */
  busy?: boolean;
}

/** Replaces the page body and keeps the shell. Switches on the error's code, never on its message. */
export function ErrorState({ error, subject = "report", gw = null, onRetry, busy = false }: ErrorStateProps) {
  const { retry, ...panel } = explain(error, subject, gw);
  return <ErrorPanel {...panel} onRetry={retry ? onRetry : undefined} busy={busy} />;
}

export function ErrorPanel({
  title,
  body,
  link,
  onRetry,
  busy,
}: Omit<Explanation, "retry"> & Pick<ErrorStateProps, "onRetry" | "busy">) {
  return (
    <div className="max-w-[656px] rounded-control border border-dashed border-input px-4 py-3.5">
      <h1 className="role-section">{title}</h1>
      {body && <p className="mt-1 whitespace-pre-line wrap-anywhere text-muted-foreground">{body}</p>}
      {link && (
        <Link
          href={link.href}
          className="mt-3 inline-block underline decoration-input underline-offset-[3px] hover:decoration-current"
        >
          {link.label}
        </Link>
      )}
      {onRetry && (
        <Button variant="secondary" className="mt-3" onClick={onRetry} disabled={busy}>
          {busy ? "Trying again" : "Try again"}
        </Button>
      )}
    </div>
  );
}
