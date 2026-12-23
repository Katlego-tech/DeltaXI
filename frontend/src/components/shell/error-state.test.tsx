import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError, UnreachableError, type ErrorCode } from "@/lib/api";
import { ErrorState } from "./error-state";

const show = (code: string, details: Record<string, unknown> = {}) =>
  render(<ErrorState error={new ApiError(404, { code, message: "developer text", details }, null)} />);

describe("ErrorState", () => {
  it.each<[ErrorCode, Record<string, unknown>, string]>([
    ["no_squad_yet", { reason: "entry_not_ingested" }, "No squad to show yet"],
    ["season_complete", { gameweek: 38 }, "The season is over"],
    ["no_report", { gameweek: 3 }, "No report was stored for gameweek 3"],
    ["strategy_not_found", { strategy_id: "x" }, "There is no such strategy"],
    ["league_not_found", { league_id: 1 }, "You are not in a league with this ID"],
    ["league_skipped", { skip_reason: "skipped — public league" }, "skipped — public league"],
    ["no_league_data", { league_id: 900, gameweek: 12 }, "No data for this league in gameweek 12"],
    ["my_picks_missing", { gameweek: 12 }, "Your own picks for gameweek 12 are missing"],
    ["entry_not_in_league", { league_id: 900, entry_id: 7 }, "That entry is not in this league"],
    ["player_not_found", { element_id: 1 }, "FPL has no player with this ID"],
    ["comparison_target_missing_picks", { entry_id: 102, gameweek: 12 }, "Entry 102\u2019s picks were not stored for gameweek 12"],
    ["no_comparison_target", {}, "You are the only entry in this league"],
    ["data_not_ready", { what: "report" }, "Your report is being built"],
    ["data_incomplete", { missing: "fixture 12" }, "FPL data is missing a piece"],
    ["db_unavailable", {}, "DeltaXI could not load this page"],
    ["internal_error", {}, "DeltaXI could not load this page"],
    ["validation_error", {}, "This address is not valid"],
  ])("explains %s without the developer text", (code, details, title) => {
    show(code, details);
    expect(screen.getByRole("heading", { level: 1, name: title })).toBeVisible();
    expect(screen.queryByText(/developer text/)).not.toBeInTheDocument();
  });

  it("falls back to the load failure for a code it does not know", () => {
    show("a_code_added_later");
    expect(screen.getByRole("heading", { level: 1, name: "DeltaXI could not load this page" })).toBeVisible();
  });

  it("gives the reason there is no squad", () => {
    show("no_squad_yet", { reason: "season_not_started", next_deadline_time: "2026-12-01T18:30:00Z" });
    expect(screen.getByText(/first deadline has not passed.*Tue 1 Dec, 18:30 UTC/)).toBeVisible();
  });

  it.each([
    ["report", "The report appears here after the next refresh."],
    ["strategies", "The strategies appear here after the next refresh."],
    ["leagues", "Your leagues appear here after the next refresh."],
    ["player", "The player appears here after the next refresh."],
  ] as const)("says what will appear on the %s page", (subject, sentence) => {
    const error = new ApiError(404, { code: "no_squad_yet", message: "", details: { reason: "entry_not_ingested" } }, null);
    render(<ErrorState error={error} subject={subject} />);
    expect(screen.getByText(`Your entry has not been loaded from FPL. ${sentence}`)).toBeVisible();
  });

  describe("while a result is not ready", () => {
    const wait = (details: Record<string, unknown>, retryAfter: number | null = 10) => {
      const error = new ApiError(503, { code: "data_not_ready", message: "developer text", details }, retryAfter);
      render(<ErrorState error={error} subject="strategies" />);
      return screen.getByRole("heading", { level: 1 });
    };
    const notRestored = { what: "x", reason: "squad_not_restored", squad_from_gameweek: 15 };
    const GIVEN_BACK = "You played Free Hit, so FPL has given your GW15 squad back to you.";

    it("shows why the squad given back after a Free Hit is missing, exactly as the API says it", () => {
      const last_error = "HTTP 503 from <b>FPL</b> for entry/1/event/15/picks/";
      const title = wait({ ...notRestored, last_error });
      expect(title).toHaveTextContent(/^Waiting for your GW15 squad$/);
      const body = screen.getByText(/You played Free Hit/);
      expect(body.textContent).toBe(
        `${GIVEN_BACK} The last attempt to fetch it failed: ${last_error}\nThis page tries again in 10 seconds.`,
      );
      expect(body.querySelector("b")).toBeNull();
    });

    it("says that this squad is not fetched yet when no attempt has failed", () => {
      expect(wait(notRestored)).toHaveTextContent(/^Waiting for your GW15 squad$/);
      const words = `${GIVEN_BACK} It has not been fetched yet. This page tries again in 10 seconds.`;
      expect(screen.getByText(words)).toBeVisible();
    });

    it("promises no other try without a Retry-After", () => {
      wait(notRestored, null);
      expect(screen.getByText(`${GIVEN_BACK} It has not been fetched yet.`)).toBeVisible();
    });

    it("says as before that anything else is being built", () => {
      expect(wait({ what: "x" })).toHaveTextContent(/^Your strategies are being built$/);
      expect(screen.getByText("This page tries again in 10 seconds.")).toBeVisible();
    });
  });

  it("links back to the league an entry is not in", () => {
    show("entry_not_in_league", { league_id: 900, entry_id: 7 });
    expect(screen.getByRole("link")).toHaveAttribute("href", "/leagues/900");
  });

  it("keeps the gameweek of the address on the way back to the league", () => {
    const error = new ApiError(404, { code: "entry_not_in_league", message: "", details: { league_id: 900 } }, null);
    render(<ErrorState error={error} subject="leagues" gw="12" />);
    expect(screen.getByRole("link", { name: "Go to the league" })).toHaveAttribute("href", "/leagues/900?gw=12");
  });

  it("leads back to the league when the rival has no picks", () => {
    show("comparison_target_missing_picks", { league_id: 900, entry_id: 102, gameweek: 12 });
    expect(screen.getByRole("link", { name: "Go to the league" })).toHaveAttribute("href", "/leagues/900");
  });

  it("offers another try when the backend does not answer", async () => {
    const onRetry = vi.fn();
    render(<ErrorState error={new UnreachableError()} onRetry={onRetry} />);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});
