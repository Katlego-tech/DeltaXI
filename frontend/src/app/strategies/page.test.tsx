import { act, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import { captaincyExample, chipsExample, generating, leagueExample, listExample } from "@/test/strategies";
import StrategyPage, { generateMetadata } from "./[id]/page";
import StrategiesPage, { metadata } from "./page";

afterEach(() => vi.useRealTimers());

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

it.each([
  ["another league", props("minileague", { league_id: "9002" })],
  ["another strategy", props("chips")],
])("starts the 60 polls again on moving back to %s", async (_, other) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const wait = (seconds: number) => act(() => vi.advanceTimersByTimeAsync(seconds * 1000));
  const narrative = { ...generating, poll_after_seconds: 2 };
  const fetchMock = mockApi({
    "/strategies/minileague": { body: { ...leagueExample, narrative } },
    "/strategies/chips": { body: { ...chipsExample, narrative } },
  });
  // Seen before, so its answer is still there and no loading comes between the two screens.
  const { rerender } = renderWithQueries(await StrategyPage(other));
  await screen.findByText(/^Claude is writing the explanation/);
  rerender(await StrategyPage(props("minileague", { league_id: "9001" })));
  await screen.findByText(/^Claude is writing the explanation/);
  await wait(130);
  expect(screen.getByText("The explanation is still being written.")).toBeVisible();

  rerender(await StrategyPage(other));
  await wait(1);
  expect(screen.getByText(/^Claude is writing the explanation/)).toBeVisible();
  const asked = fetchMock.mock.calls.length;
  await wait(10);
  expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(asked + 4);
});
