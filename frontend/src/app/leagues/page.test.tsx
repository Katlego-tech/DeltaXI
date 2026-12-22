import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { differentialsExample, leaguesExample, overviewExample } from "@/test/leagues";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import LeaguePage, { generateMetadata } from "./[id]/page";
import LeaguesPage from "./page";

const props = (id: string, query: Record<string, string | string[]>) => ({
  params: Promise.resolve({ id }),
  searchParams: Promise.resolve(query),
});

it("lists the leagues", async () => {
  mockApi({ "/leagues": { body: leaguesExample } });
  renderWithQueries(<LeaguesPage />);
  expect(await screen.findByRole("link", { name: "Invented league 900" })).toBeVisible();
});

it.each([
  [{}, "Differential radar"],
  [{ view: "threat" }, "Threat table"],
  [{ view: "something else" }, "Differential radar"],
])("opens the view the address %o names", async (query, view) => {
  mockApi({
    "/leagues/900/overview": { body: overviewExample },
    "/leagues/900/differentials": { body: differentialsExample },
  });
  renderWithQueries(await LeaguePage(props("900", query)));
  expect(await screen.findByRole("heading", { level: 1, name: "Invented league 900" })).toBeVisible();
  expect(screen.getByRole("link", { name: view })).toHaveAttribute("aria-current", "page");
  expect(await generateMetadata(props("900", query))).toEqual({ title: view });
});

it("lets the API judge the league and the gameweek of the address", async () => {
  const fetchMock = mockApi({ "/leagues/abc/overview": { status: 422, body: apiError("validation_error") } });
  renderWithQueries(await LeaguePage(props("abc", { gw: "x&y", view: "threat" })));
  expect(await screen.findByRole("heading", { level: 1, name: "This address is not valid" })).toBeVisible();
  expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/leagues\/abc\/overview\?gw=x%26y$/);
});
