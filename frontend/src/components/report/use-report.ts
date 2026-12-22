import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { whenReady } from "@/components/shell/query-provider";
import { useLastError } from "@/components/shell/use-last-error";
import { getReport } from "@/lib/api";

const MAX_POLLS = 60;

/** The report, asked for again while Claude is still writing its summary. */
export function useReport(gw: string | null) {
  /** Answers in a row that said "generating"; the first of them is not a poll. */
  const [waits, setWaits] = useState(0);
  const [counted, setCounted] = useState("");
  const paused = waits > MAX_POLLS;

  const query = useQuery({
    queryKey: ["report", gw],
    queryFn: ({ signal }) => getReport(gw, signal),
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
    report: query.data,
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
