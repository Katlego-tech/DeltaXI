import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";
import { createQueryClient, QueryProvider } from "@/components/shell/query-provider";

type Reply = { status?: number; body: unknown; headers?: Record<string, string> } | "unreachable";

/** Answers each API path as the backend would; a path that is not listed cannot be reached. */
export function mockApi(replies: Record<string, Reply>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const { pathname } = new URL(String(input));
    const reply = replies[pathname.replace("/api/v1", "")] ?? "unreachable";
    if (reply === "unreachable") throw new TypeError("Failed to fetch");
    return new Response(JSON.stringify(reply.body), {
      status: reply.status ?? 200,
      headers: { "Content-Type": "application/json", ...reply.headers },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export const apiError = (code: string, details: Record<string, unknown> = {}) => ({
  error: { code, message: `developer text for ${code}`, details },
});

export function renderWithQueries(ui: ReactElement) {
  const client = createQueryClient({ retryDelay: 0 });
  // As a wrapper, so that `rerender` keeps the same client, as moving inside the app does.
  return render(ui, { wrapper: ({ children }) => <QueryProvider client={client}>{children}</QueryProvider> });
}

/** Matches the innermost element that reads exactly so, or holds a match, whatever inside it is marked as a fact. */
export const reads = (words: string | RegExp) => (_: string, element: Element | null) => {
  const matches = (node: Element) => {
    const text = node.textContent!.replace(/\s+/g, " ").trim();
    return typeof words === "string" ? text === words : words.test(text);
  };
  return !!element && matches(element) && ![...element.children].some(matches);
};
