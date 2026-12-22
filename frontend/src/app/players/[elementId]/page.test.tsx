import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { playerExample } from "@/test/player";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import PlayerPage, { metadata } from "./page";

const open = async (elementId: string, query: Record<string, string | string[]> = {}) =>
  renderWithQueries(
    await PlayerPage({ params: Promise.resolve({ elementId }), searchParams: Promise.resolve(query) }),
  );

it("opens the player the address names, with the way back it carries", async () => {
  mockApi({ "/players/411": { body: playerExample } });
  await open("411", { league: "900", entry: ["102", "103"], gw: "12" });
  expect(await screen.findByRole("heading", { level: 1, name: "Erling Haaland" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Squad comparison" })).toHaveAttribute("href", "/leagues/900/entries/102?gw=12");
  expect(metadata).toEqual({ title: "Player" });
});

it("lets the API judge the address, and asks for nothing but the player", async () => {
  const fetchMock = mockApi({ "/players/a%3Fb": { status: 422, body: apiError("validation_error") } });
  await open("a?b", { gw: "12" });
  expect(await screen.findByRole("heading", { level: 1, name: "This address is not valid" })).toBeVisible();
  expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/api\/v1\/players\/a%3Fb$/);
});
