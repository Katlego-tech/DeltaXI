import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import healthExample from "@/lib/__fixtures__/health.json";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import { HealthBadge } from "./health-badge";

const refresh = healthExample.refresh;
// The "FPL down" variant of api.md §5.1.
const fplDown = {
  ...healthExample,
  status: "stale",
  upstream: "down",
  stale: {
    reason: "upstream_down",
    since: "2026-11-29T19:51:10Z",
    age_seconds: 1840,
    last_error: "FPL unavailable after 4 attempts",
  },
  refresh: {
    ...refresh,
    reference: { ...refresh.reference, last_run_status: "failed", last_error: "FPL unavailable after 4 attempts" },
  },
};
const noRun = { last_success_at: null, last_run_status: null, last_run_at: null, last_error: null };

const badge = (name: string) => screen.findByRole("button", { name });

describe("HealthBadge", () => {
  it.each([
    ["FPL data up to date", { body: healthExample }],
    ["FPL cannot be reached", { body: fplDown }],
    ["Cache down", { body: { ...healthExample, status: "partial", redis: "down", degraded: ["redis"] } }],
    [
      "Database down",
      {
        status: 503,
        body: { ...healthExample, gameweek: null, status: "partial", db: "down", degraded: ["db"], refresh: null },
      },
    ],
    [
      "No FPL data loaded yet",
      { body: { ...healthExample, gameweek: null, refresh: { reference: noRun, entry: noRun, league: noRun } } },
    ],
    ["DeltaXI is offline", { status: 500, body: apiError("internal_error") }],
    ["DeltaXI is offline", "unreachable" as const],
  ])("says %s", async (words, reply) => {
    mockApi({ "/health": reply });
    renderWithQueries(<HealthBadge />);
    expect(await badge(words)).toBeVisible();
  });

  it("claims nothing before the first answer", () => {
    mockApi({ "/health": { body: healthExample } });
    renderWithQueries(<HealthBadge />);
    expect(screen.getByRole("button")).toHaveAccessibleName("Checking FPL data");
  });

  it("puts the database before FPL when both are down", async () => {
    mockApi({ "/health": { status: 503, body: { ...fplDown, db: "down", degraded: ["db"], refresh: null } } });
    renderWithQueries(<HealthBadge />);
    expect(await badge("Database down")).toBeVisible();
  });

  it("a missing Claude key changes the details, not the badge", async () => {
    mockApi({ "/health": { body: { ...healthExample, claude: "missing" } } });
    renderWithQueries(<HealthBadge />);
    await userEvent.click(await badge("FPL data up to date"));
    expect(screen.getByRole("dialog")).toHaveTextContent("Written summaries are off: no Anthropic key");
  });

  it("opens the details by keyboard and shows the last success and error of each refresh", async () => {
    const user = userEvent.setup();
    mockApi({ "/health": { body: fplDown } });
    renderWithQueries(<HealthBadge />);
    const button = await badge("FPL cannot be reached");
    await user.tab();
    expect(button).toHaveFocus();
    await user.keyboard("{Enter}");
    const details = within(screen.getByRole("dialog", { name: "Data health" }));
    expect(details.getByText("29 Nov, 19:49 UTC")).toBeVisible();
    expect(details.getByText("FPL unavailable after 4 attempts")).toBeVisible();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });
});
