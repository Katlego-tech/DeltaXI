import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReportResponse } from "@/lib/api";
import { afterFreeHit } from "@/test/free-hit";
import { apiError, mockApi, renderWithQueries } from "@/test/render";
import { absent, fact, generating, reportExample, showReport, withNarrative } from "@/test/report";
import { ReportScreen } from "./report-screen";

const summary = () => screen.getByRole("region", { name: "Summary" });
const sentences = reportExample.narrative.sentences!;
const cited = () => [...document.querySelectorAll("[data-cited]")];

describe("a written summary", () => {
  it("prints every sentence, says which are general, and who wrote it when", async () => {
    await showReport();
    const items = within(summary()).getAllByRole("listitem");
    expect(items).toHaveLength(sentences.length);
    sentences.forEach(({ text }, i) => expect(items[i]).toHaveTextContent(text));
    expect(items[2]).toHaveTextContent("General advice");
    expect(within(items[2]!).queryByRole("button")).not.toBeInTheDocument();
    expect(summary()).toHaveTextContent(
      "Written by Claude (claude-opus-5-5) from the facts on this page, 29 Nov, 19:53 UTC",
    );
  });

  it("dates a carried summary by its writing and its last check", async () => {
    await showReport(
      withNarrative({
        state: "carried",
        carried_from_generated_at: "2026-11-29T19:53:04Z",
        generated_at: "2026-11-29T21:10:00Z",
      }),
    );
    expect(summary()).toHaveTextContent(
      "Written by Claude (claude-opus-5-5) 29 Nov, 19:53 UTC, still true at 29 Nov, 21:10 UTC",
    );
  });

  it("prints markup in a sentence as text", async () => {
    const text = 'Raya <img src="x" alt="planted"> **starts**.';
    await showReport(withNarrative({ sentences: [{ ...sentences[0]!, text }] }));
    expect(within(summary()).getByText(text)).toBeVisible();
    expect(screen.queryByAltText("planted")).not.toBeInTheDocument();
  });
});

describe("cited facts", () => {
  const show = (index: number) => within(within(summary()).getAllByRole("listitem")[index]!).getByRole("button");

  it("marks one sentence's facts at a time", async () => {
    await showReport();
    expect(cited()).toHaveLength(0);
    await userEvent.click(show(0));
    expect(cited()).toEqual(
      ["status", "chance_of_playing_next_round", "news"].map((field) => fact(`/squad/players/504/${field}`)),
    );
    expect(show(0)).toHaveAccessibleName("Hide facts");

    await userEvent.click(show(1));
    expect(cited()).not.toContain(fact("/squad/players/504/status"));
    expect(cited()).toContain(fact("/squad/players/165/news"));
    expect(show(0)).toHaveAccessibleName("Show 3 facts");

    await userEvent.click(show(1));
    expect(cited()).toHaveLength(0);
  });

  it("climbs from a value the screen does not show to the cell that holds it", async () => {
    await showReport(
      withNarrative({ sentences: [{ ...sentences[0]!, fact_refs: ["/squad/players/504/fixtures/1/kickoff_time"] }] }),
    );
    await userEvent.click(show(0));
    expect(cited()).toEqual([fact("/squad/players/504/fixtures/1")]);
  });

  it("marks the two gameweeks of the head, which Claude cites without /squad", async () => {
    await showReport(
      withNarrative({ sentences: [{ ...sentences[0]!, fact_refs: ["/gameweek", "/squad_as_of_gameweek"] }] }),
    );
    await userEvent.click(show(0));
    expect(cited().map((element) => element.textContent)).toEqual(["13", "GW12"]);
    expect(within(summary()).getAllByRole("listitem")).toHaveLength(1);
  });

  it("marks the gameweek the squad is from, with and without a Free Hit", async () => {
    const both = withNarrative({
      sentences: [{ ...sentences[0]!, fact_refs: ["/squad_as_of_gameweek", "/squad_from_gameweek"] }],
    });
    const { unmount } = await showReport(both);
    await userEvent.click(show(0));
    expect(cited().map((element) => element.textContent)).toEqual(["GW12"]);
    unmount();
    await showReport(afterFreeHit(both));
    await userEvent.click(show(0));
    expect(cited().map((element) => element.textContent)).toEqual(["GW12", "GW11"]);
    expect(within(summary()).getAllByRole("listitem")).toHaveLength(1);
  });

  it("lists a cited value that is nowhere on the screen", async () => {
    await showReport(
      withNarrative({
        sentences: [
          { ...sentences[0]!, fact_refs: ["/squad/players/504/transfers_in_event", "/counts/windows/short"] },
        ],
      }),
    );
    await userEvent.click(show(0));
    expect(cited()).toHaveLength(0);
    expect(summary()).toHaveTextContent("Vuskovic, transfers in event: 18,177");
    expect(summary()).toHaveTextContent("windows short: 3");
  });
});

describe("no written summary", () => {
  it.each([
    ["no_key", "No summary: no Anthropic key is set. Add one to the backend settings to get written summaries. Everything else on this page works without it."],
    ["api_error", "No summary: Claude could not be reached. DeltaXI can try again in about 10 minutes."],
    ["refused", "No summary: Claude declined to write one for these facts."],
    ["rejected_grounding", "No summary: the text did not match the facts, so it was thrown away."],
    ["ceiling_reached", "No summary: this gameweek\u2019s spending limit for summaries is reached."],
    ["not_requested", "No summary was asked for."],
  ] as const)("says why for %s and keeps the facts", async (reason, words) => {
    await showReport(withNarrative(absent(reason)));
    expect(within(summary()).getByText(words)).toBeVisible();
    expect(summary()).not.toHaveTextContent("Written by Claude");
    expect(fact("/squad/players/504/form")).toHaveTextContent("4.8");
  });
});

describe("a summary being written", () => {
  afterEach(() => vi.useRealTimers());

  async function startPolling() {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const replies: Parameters<typeof mockApi>[0] = { "/report": { body: withNarrative(generating) } };
    const fetchMock = mockApi(replies);
    renderWithQueries(<ReportScreen gw={null} />);
    await screen.findByText("Claude is writing the summary. The facts below are complete.");
    const answer = (body: ReportResponse) => void (replies["/report"] = { body });
    return { fetchMock, answer, replies };
  }
  const wait = (seconds: number) => act(() => vi.advanceTimersByTimeAsync(seconds * 1000));

  it("asks again after the seconds the API names and stops once the text is there", async () => {
    const { fetchMock, answer } = await startPolling();
    expect(fact("/squad/players/504/form")).toHaveTextContent("4.8");
    await wait(4);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    answer(reportExample);
    await wait(2);
    expect(within(summary()).getByText(sentences[0]!.text)).toBeVisible();
    await wait(30);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("replaces the whole screen when a poll brings other facts", async () => {
    const { answer } = await startPolling();
    answer({ ...reportExample, facts_hash: "0".repeat(64), facts: { ...reportExample.facts, bank: 12 } });
    await wait(6);
    expect(fact("/squad/bank")).toHaveTextContent("£1.2m");
    expect(within(summary()).getByText(sentences[0]!.text)).toBeVisible();
  });

  it("keeps the facts and goes on asking when a poll fails", async () => {
    const { replies, answer } = await startPolling();
    replies["/report"] = { status: 404, body: apiError("no_report", { gameweek: 13 }) };
    await wait(6);
    expect(fact("/squad/players/504/form")).toHaveTextContent("4.8");
    answer(reportExample);
    await wait(6);
    expect(within(summary()).getByText(sentences[0]!.text)).toBeVisible();
  });

  it("stops after 60 polls until asked to check again", async () => {
    const { fetchMock, answer } = await startPolling();
    await wait(270);
    expect(screen.queryByRole("button", { name: "Check again" })).not.toBeInTheDocument();
    await wait(60);
    expect(fetchMock).toHaveBeenCalledTimes(61);
    expect(within(summary()).getByText("The summary is still being written.")).toBeVisible();
    await wait(60);
    expect(fetchMock).toHaveBeenCalledTimes(61);
    answer(reportExample);
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(
      screen.getByRole("button", { name: "Check again" }),
    );
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "Summary" }));
    expect(await within(summary()).findByText(sentences[0]!.text)).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(62);
  });
});
