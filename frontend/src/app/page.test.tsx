import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import Page from "./page";

it.each([
  ["No squad to show yet", { status: 404, body: apiError("no_squad_yet", { reason: "entry_not_ingested" }) }],
  // The report route does not exist in the backend yet; this page's own address is fine.
  ["DeltaXI could not load this page", { status: 404, body: apiError("not_found", { path: "/api/v1/report" }) }],
  ["DeltaXI could not load this page", "unreachable" as const],
])("shows %s from the real reply", async (title, reply) => {
  mockApi({ "/report": reply });
  renderWithQueries(<Page />);
  expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
});

it("heads the page with the gameweek and the squad's date once a report exists", async () => {
  // The envelope of the api.md §5.3 example.
  mockApi({
    "/report": {
      body: {
        gameweek: 13,
        squad_as_of_gameweek: 12,
        generated_at: "2026-11-29T19:51:30Z",
        status: "complete",
        partial: null,
        stale: null,
      },
    },
  });
  renderWithQueries(<Page />);
  expect(await screen.findByRole("heading", { level: 1, name: "Gameweek 13 report" })).toBeVisible();
  expect(screen.getByText(/Squad as of the GW12 deadline/)).toBeVisible();
  expect(screen.getByText("Facts built 29 Nov, 19:51 UTC")).toBeVisible();
});
