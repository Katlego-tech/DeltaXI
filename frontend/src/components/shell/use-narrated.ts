import { useQuery, type QueryFunctionContext } from "@tanstack/react-query";
import { useState } from "react";
import type { NarrativeCommon } from "@/lib/api";
import { whenReady } from "./query-provider";
import { useLastError } from "./use-last-error";

const MAX_POLLS = 60;

/** One GET whose answer carries a text by Claude, asked for again while the text is being written. */
export function useNarrated<T extends { narrative: NarrativeCommon }>(
  queryKey: (string | null)[],
  get: (signal: AbortSignal) => Promise<T>,
) {
  /** Answers in a row that said "generating"; the first of them is not a poll. */
  const [waits, setWaits] = useState(0);
  const [counted, setCounted] = useState("");
  const paused = waits > MAX_POLLS;

  const query = useQuery({
    queryKey,
    queryFn: ({ signal }: QueryFunctionContext) => get(signal),
    refetchInterval: (current) => {
      const seconds = current.state.data?.narrative.poll_after_seconds;
      return seconds ? !paused && seconds * 1000 : whenReady(current);
    },
  });

  const answer = `${query.dataUpdatedAt} ${query.errorUpdateCount}`;
  if (answer !== counted) {
    setCounted(answer);
    setWaits(query.data?.narrative.state === "generating" ? waits + 1 : 0);
  }

  return {
    data: query.data,
    error: useLastError(query),
    isFetching: query.isFetching,
    refetch: () => void query.refetch(),
    paused,
    checkAgain: () => {
      setWaits(1);
      void query.refetch();
    },
  };
}
