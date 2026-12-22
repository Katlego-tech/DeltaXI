import { useQuery, type QueryFunctionContext } from "@tanstack/react-query";
import { useLastError } from "@/components/shell/use-last-error";
import { getDifferentials, getLeagues, getOverview } from "@/lib/api";

function useApi<T>(queryKey: (string | null)[], get: (signal: AbortSignal) => Promise<T>) {
  const query = useQuery({ queryKey, queryFn: ({ signal }: QueryFunctionContext) => get(signal) });
  return {
    data: query.data,
    error: useLastError(query),
    isFetching: query.isFetching,
    refetch: () => void query.refetch(),
  };
}

export const useLeagues = () => useApi(["leagues"], getLeagues);

/** One answer for both views of a league. */
export const useOverview = (id: string, gw: string | null) =>
  useApi(["overview", id, gw], (signal) => getOverview(id, gw, signal));

export const useDifferentials = (id: string, gw: string | null) =>
  useApi(["differentials", id, gw], (signal) => getDifferentials(id, gw, signal));
