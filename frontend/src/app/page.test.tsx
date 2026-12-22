import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import { reportExample } from "@/test/report";
import Page from "./page";

const open = async (query: Record<string, string | string[]> = {}) =>
  renderWithQueries(await Page({ params: Promise.resolve({}), searchParams: Promise.resolve(query) }));

it.each([
  ["No squad to show yet", { status: 404, body: apiError("no_squad_yet", { reason: "entry_not_ingested" }) }],
  // An API that does not know the route is a fault between the two programs; the address is fine.
  ["DeltaXI could not load this page", { status: 404, body: apiError("not_found", { path: "/api/v1/report" }) }],
  ["DeltaXI could not load this page", "unreachable" as const],
])("shows %s from the real reply", async (title, reply) => {
  mockApi({ "/report": reply });
  await open();
  expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
});

it("shows the report for the next gameweek", async () => {
  const fetchMock = mockApi({ "/report": { body: reportExample } });
  await open();
  expect(await screen.findByRole("heading", { level: 1, name: "Gameweek 13 report" })).toBeVisible();
  expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/api\/v1\/report$/);
});

it("passes the gameweek of the address on as it stands", async () => {
  const fetchMock = mockApi({ "/report": { status: 422, body: apiError("validation_error") } });
  await open({ gw: "x&y" });
  expect(await screen.findByRole("heading", { level: 1, name: "This address is not valid" })).toBeVisible();
  expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/report\?gw=x%26y$/);
});
