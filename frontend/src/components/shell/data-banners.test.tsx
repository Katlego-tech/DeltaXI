import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { DataBanners } from "./data-banners";

// api.md §5.1 (stale) and §3.4 (partial), the invented league 900.
const stale = { reason: "upstream_down", since: "2026-11-29T19:51:10Z", age_seconds: 1840, last_error: null } as const;
const partial = {
  leagues: [{ league_id: 900, n_entries: 4, expected_entries: 5, missing_entry_ids: [105], missing_count: 1 }],
};

it("shows nothing for complete data", () => {
  const { container } = render(<DataBanners stale={null} partial={null} gameweek={12} />);
  expect(container).toBeEmptyDOMElement();
});

it("shows both causes, stale first", () => {
  render(<DataBanners stale={stale} partial={partial} gameweek={12} />);
  const [first, second] = screen.getAllByRole("listitem");
  expect(first).toHaveTextContent(
    "FPL cannot be reached. You are looking at the last good data, from 29 Nov, 19:51 UTC, 30 min old.",
  );
  expect(second).toHaveTextContent("League 900 is incomplete. Computed over 4 of 5 entries. 1 entry is missing: 105.");
});
