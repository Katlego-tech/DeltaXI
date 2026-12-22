import type { UseQueryResult } from "@tanstack/react-query";
import { useState } from "react";

/**
 * React Query clears a query's error while it asks again. The screen keeps the last one until there
 * is an answer, so a retry does not flash the loading state.
 */
export function useLastError({ error, isSuccess }: Pick<UseQueryResult, "error" | "isSuccess">) {
  const [last, setLast] = useState<Error | null>(null);
  const current = isSuccess ? null : (error ?? last);
  if (current !== last) setLast(current);
  return current;
}
