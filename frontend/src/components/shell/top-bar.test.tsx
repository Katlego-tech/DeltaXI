import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import healthExample from "@/lib/__fixtures__/health.json";
import meExample from "@/lib/__fixtures__/me.json";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import { TopBar } from "./top-bar";

const route = vi.hoisted(() => ({ pathname: "/", search: "" }));
vi.mock("next/navigation", () => ({
  usePathname: () => route.pathname,
  useSearchParams: () => new URLSearchParams(route.search),
}));

const LINKS = [
  ["Report", "/"],
  ["Strategies", "/strategies"],
  ["Leagues", "/leagues"],
] as const;

const mainNav = () => within(screen.getByRole("navigation", { name: "Main" }));

beforeEach(() => {
  route.pathname = "/";
  route.search = "";
  mockApi({ "/health": { body: healthExample }, "/me": { body: meExample } });
});

describe("main navigation", () => {
  it("links the three destinations, and the wordmark home", () => {
    renderWithQueries(<TopBar />);
    for (const [label, href] of LINKS) {
      expect(mainNav().getByRole("link", { name: label })).toHaveAttribute("href", href);
    }
    expect(screen.getByRole("link", { name: "DeltaXI" })).toHaveAttribute("href", "/");
  });

  it.each([
    ["/", "Report"],
    ["/strategies", "Strategies"],
    ["/strategies/captaincy", "Strategies"],
    ["/leagues/900/entries/102", "Leagues"],
    ["/players/411", "Report"],
    ["/players/411?gw=12", "Report"],
    ["/players/9008?league=900", "Leagues"],
    ["/players/9008?league=nonsense", "Report"],
    ["/players/411?strategy=captaincy", "Strategies"],
    ["/players/411?strategy=minileague&league=9001", "Strategies"],
    ["/players/411?strategy=nonsense", "Report"],
  ])("marks the destination that %s belongs to", (address, current) => {
    [route.pathname = "/", route.search = ""] = address.split("?");
    renderWithQueries(<TopBar />);
    const marked = mainNav().getAllByRole("link").filter((link) => link.getAttribute("aria-current") === "page");
    expect(marked.map((link) => link.textContent)).toEqual([current]);
  });

  it("is reached by Tab in reading order: wordmark, links, health", async () => {
    const user = userEvent.setup();
    renderWithQueries(<TopBar />);
    const health = await screen.findByRole("button", { name: "FPL data up to date" });
    const order = [screen.getByRole("link", { name: "DeltaXI" }), ...mainNav().getAllByRole("link"), health];
    for (const element of order) {
      await user.tab();
      expect(element).toHaveFocus();
    }
  });
});

describe("phone menu", () => {
  it("opens with the same links and the deadline, and closes on Escape returning focus", async () => {
    const user = userEvent.setup();
    renderWithQueries(<TopBar />);
    await screen.findByText("GW13 deadline Tue 1 Dec, 18:30 UTC");
    const button = screen.getByRole("button", { name: "Menu" });
    expect(button).toHaveAttribute("aria-expanded", "false");

    await user.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("dialog", { name: "Menu" });
    expect(button).toHaveAttribute("aria-controls", menu.id);
    const links = within(within(menu).getByRole("navigation", { name: "Main" })).getAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href")])).toEqual(LINKS.map((link) => [...link]));
    expect(within(menu).getByText("GW13 deadline Tue 1 Dec, 18:30 UTC")).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it("closes when a destination is chosen", async () => {
    const user = userEvent.setup();
    renderWithQueries(<TopBar />);
    await user.click(screen.getByRole("button", { name: "Menu" }));
    const link = within(screen.getByRole("dialog")).getByRole("link", { name: "Leagues" });
    link.addEventListener("click", (event) => event.preventDefault());
    await user.click(link);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("deadline", () => {
  it.each([
    ["the endpoint fails", { status: 404, body: apiError("not_found", { path: "/api/v1/me" }) }],
    ["the season is over", { body: { ...meExample, next_gameweek: null, next_deadline_time: null } }],
  ])("is absent when %s", async (_, reply) => {
    const fetchMock = mockApi({ "/health": { body: healthExample }, "/me": reply });
    renderWithQueries(<TopBar />);
    await screen.findByRole("button", { name: "FPL data up to date" });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/deadline/)).not.toBeInTheDocument();
  });
});
