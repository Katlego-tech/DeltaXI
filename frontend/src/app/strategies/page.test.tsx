import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import { captaincyExample, leagueExample, listExample } from "@/test/strategies";
import StrategyPage, { generateMetadata } from "./[id]/page";
import StrategiesPage, { metadata } from "./page";

const props = (id: string, query: Record<string, string | string[]> = {}) => ({
  params: Promise.resolve({ id }),
  searchParams: Promise.resolve(query),
});

it("lists the strategies", async () => {
  mockApi({ "/strategies": { body: listExample } });
  renderWithQueries(<StrategiesPage />);
  expect(await screen.findByRole("link", { name: "Captaincy" })).toBeVisible();
  expect(metadata).toEqual({ title: "Strategies" });
});

it("opens the strategy the address names, without a league", async () => {
  const fetchMock = mockApi({ "/strategies/captaincy": { body: captaincyExample } });
  renderWithQueries(await StrategyPage(props("captaincy")));
  expect(await screen.findByRole("heading", { level: 1, name: "Captaincy, gameweek 13" })).toBeVisible();
  expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/strategies\/captaincy$/);
  expect(await generateMetadata(props("captaincy"))).toEqual({ title: "Captaincy" });
});

it("passes the league of the address on, once", async () => {
  const fetchMock = mockApi({ "/strategies/minileague": { body: leagueExample } });
  renderWithQueries(await StrategyPage(props("minileague", { league_id: ["9001", "9002"] })));
  expect(await screen.findByRole("heading", { level: 1, name: /Invented league 9001/ })).toBeVisible();
  expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/strategies\/minileague\?league_id=9001$/);
});

it("lets the API judge an address nobody knows", async () => {
  mockApi({ "/strategies/constructor": { status: 404, body: apiError("strategy_not_found") } });
  renderWithQueries(await StrategyPage(props("constructor")));
  expect(await screen.findByRole("heading", { level: 1, name: "There is no such strategy" })).toBeVisible();
  expect(await generateMetadata(props("constructor"))).toEqual({ title: "Strategy" });
});
