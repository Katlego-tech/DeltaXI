"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { ApiError } from "@/lib/api";

const RETRIES = 2;

/** A 4xx or a "not built yet" stays true when asked again at once; a dropped connection may not. */
const mayRecover = (error: Error) =>
  !(error instanceof ApiError) || error.code === "db_unavailable" || error.code === "internal_error";

/** Asks again after `Retry-After` while the API says the data is still being built. */
export const whenReady = ({ state: { error } }: { state: { error: Error | null } }) =>
  error instanceof ApiError && error.code === "data_not_ready" && error.retryAfter ? error.retryAfter * 1000 : false;

export function createQueryClient({ retryDelay }: { retryDelay?: number } = {}) {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 60_000,
        // The API runs on this machine, so the browser being offline says nothing about it.
        networkMode: "always",
        retry: (failures, error) => failures < RETRIES && mayRecover(error),
        ...(retryDelay === undefined ? {} : { retryDelay }),
        refetchInterval: whenReady,
      },
    },
  });
}

export function QueryProvider({ children, client }: { children: ReactNode; client?: QueryClient }) {
  const [queryClient] = useState(() => client ?? createQueryClient());
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
