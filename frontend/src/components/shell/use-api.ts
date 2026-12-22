import { useQuery, type QueryFunctionContext } from "@tanstack/react-query";
import { useLastError } from "./use-last-error";

/** One GET of the API, with what a screen needs to show it, its failure and another try. */
export function useApi<T>(queryKey: (string | null)[], get: (signal: AbortSignal) => Promise<T>) {
  const query = useQuery({ queryKey, queryFn: ({ signal }: QueryFunctionContext) => get(signal) });
  return {
    data: query.data,
    error: useLastError(query),
    isFetching: query.isFetching,
    refetch: () => void query.refetch(),
  };
}
