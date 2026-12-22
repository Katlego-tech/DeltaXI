import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import { squadExample } from "@/test/squad";
import SquadPage, { metadata } from "./page";

const open = async (id: string, entryId: string, query: Record<string, string | string[]> = {}) =>
  renderWithQueries(
    await SquadPage({ params: Promise.resolve({ id, entryId }), searchParams: Promise.resolve(query) }),
  );

it("compares my squad with the entry the address names", async () => {
  mockApi({ "/leagues/900/entries/102/squad": { body: squadExample } });
  await open("900", "102");
  expect(await screen.findByRole("heading", { level: 1, name: "You and Invented entry B" })).toBeVisible();
  expect(metadata).toEqual({ title: "Squad comparison" });
});

it("lets the API judge the league, the entry and the gameweek", async () => {
  const path = "/leagues/9%3F0/entries/a%23b/squad";
  const fetchMock = mockApi({ [path]: { status: 422, body: apiError("validation_error") } });
  await open("9?0", "a#b", { gw: ["x&y", "3"] });
  expect(await screen.findByRole("heading", { level: 1, name: "This address is not valid" })).toBeVisible();
  expect(String(fetchMock.mock.calls[0]?.[0])).toBe(`http://localhost:8000/api/v1${path}?gw=x%26y`);
});
